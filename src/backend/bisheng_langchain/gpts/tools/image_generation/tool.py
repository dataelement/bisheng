"""One Images API implementation shared by configured and legacy image tools."""

import asyncio
import base64
import json
import logging
import re
import time
from collections.abc import Callable
from io import BytesIO
from urllib.parse import quote, urlsplit, urlunsplit

import httpx
from langchain_core.tools import BaseTool
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)
IMAGE_TOOL_KEYS = frozenset({"image_generation", "dalle_image_generator"})
MAX_IMAGE_BYTES = 20 * 1024 * 1024
MAX_RESPONSE_BYTES = 64 * 1024 * 1024
MAX_INPUT_BYTES = 10 * 1024 * 1024
MAX_INPUT_TOTAL = 32 * 1024 * 1024
MAX_INPUT_PIXELS = 24_000_000
MAX_INPUT_COUNT = 8
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
IMAGE_DESCRIPTION = (
    "根据提示词生成图像。上色、修改或合成时按用户选择的图序传入所有原图，并说明各图用途。"
    "原图缺失、同名或指代不明时先请用户选择。仅识图或提取文字时不要调用。"
)
OMITTED = object()


class ImageGenerationError(ValueError):
    """Safe failure text without upstream bodies or credentials."""


class ImageEditRejected(ImageGenerationError):
    """The configured service rejected an edit. Never retry as text-only generation."""


def normalize_image_config(value: dict, *, legacy: bool = True) -> dict[str, str]:
    if value.get("provider") not in (None, "", "openai") or value.get("azure_endpoint"):
        raise ImageGenerationError("Azure is not supported. Configure an OpenAI-compatible image service.")
    base = value.get("openai_api_base", "https://api.openai.com/v1")
    model = value.get("model", "dall-e-3" if legacy else "")
    key = value.get("openai_api_key", "")
    if not all(isinstance(item, str) and item.strip() for item in (base, model, key)):
        raise ImageGenerationError("API address, API key and model are required.")
    if len(model) > 200 or any(ord(c) < 32 for c in model + key):
        raise ImageGenerationError("Invalid image generation configuration.")
    if not key.strip("*"):
        raise ImageGenerationError("Enter a valid API key.")
    try:
        parsed = urlsplit(base.strip())
        if (
            parsed.scheme not in ("http", "https")
            or not parsed.hostname
            or any(c.isspace() for c in base.strip())
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.port == 0
        ):
            raise ValueError
        path = re.sub(r"/images/(?:generations|edits)/?$", "", parsed.path.rstrip("/"))
        base = urlunsplit((parsed.scheme, parsed.netloc, path.rstrip("/"), "", ""))
    except ValueError:
        raise ImageGenerationError(
            "Enter a valid HTTP(S) API base URL without credentials or query parameters."
        ) from None
    proxy = value.get("openai_proxy") or ""
    if not isinstance(proxy, str):
        raise ImageGenerationError("Invalid image proxy.")
    return {
        "openai_api_base": base,
        "openai_api_key": key.strip(),
        "model": model.strip(),
        "openai_proxy": proxy.strip(),
    }


class ImageNotSubmitted(ImageGenerationError):
    """Connection failed before the provider received any request."""


class ImageOutcomeUnknown(ImageGenerationError):
    """The service may have received the request. Do not retry."""


def image_mime(data: bytes, *, source: bool = True) -> str:
    try:
        if not isinstance(data, bytes) or not data or len(data) > (MAX_INPUT_BYTES if source else MAX_IMAGE_BYTES):
            raise ValueError
        with Image.open(BytesIO(data), formats=("PNG", "JPEG", "WEBP")) as image:
            if (
                image.width * image.height > (MAX_INPUT_PIXELS if source else 40_000_000)
                or getattr(image, "n_frames", 1) != 1
            ):
                raise ValueError
            mime = Image.MIME[image.format]
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
        return mime
    except (ValueError, KeyError, SyntaxError, OSError, Image.DecompressionBombError):
        raise ImageGenerationError("图片损坏、格式或大小不支持，请重新选择静态 PNG、JPEG 或 WebP。") from None


class ImageInput(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    query: str = Field(min_length=1, max_length=8000, description="Description of the image to generate.")

    # LangChain forwards Pydantic defaults. Exclude the omitted default while
    # rejecting explicitly supplied null, so old text-only calls stay intact.
    image_refs: list[str] = Field(
        default=None,
        exclude_if=lambda value: value is None,
        description="用户选定的有序原图引用。仅用本轮提供的完整引用列表，不接受路径或网址。纯文生图省略。",
    )


class ImageGenerationTool(BaseTool):
    name: str = "image_generation"
    description: str = IMAGE_DESCRIPTION
    args_schema: type[BaseModel] = ImageInput
    image_config: dict[str, str] = Field(exclude=True, repr=False)
    upload_image: Callable[[bytes, str], str] | None = Field(default=None, exclude=True, repr=False)

    resolve_images: Callable | None = Field(default=None, exclude=True, repr=False)
    save_images: Callable | None = Field(default=None, exclude=True, repr=False)
    fetch_image: Callable | None = Field(default=None, exclude=True, repr=False)

    def prepare(self, query: str, image_refs=OMITTED) -> list[tuple[bytes, str]]:
        if not isinstance(query, str) or not query.strip() or len(query) > 8000:
            raise ImageGenerationError("Enter an image description of up to 8000 characters.")
        if re.search(r"X-Amz-Signature=|data:image/[^,]*;base64,", query, re.I):
            raise ImageGenerationError("请用参考图选择原件，提示词中请勿填写文件凭据或图片编码。")
        if image_refs is OMITTED:
            return []
        if not isinstance(image_refs, list) or not image_refs or not all(isinstance(x, str) and x for x in image_refs):
            raise ImageGenerationError("参考图为空或无效，请重新选择。")
        if len(image_refs) > MAX_INPUT_COUNT:
            raise ImageGenerationError(f"一次最多支持 {MAX_INPUT_COUNT} 张参考图，请减少图片后重新发起。")
        if self.resolve_images is None or self.save_images is None:
            raise ImageGenerationError("当前入口不支持参考图，请升级后重新选择。")
        result = []
        total = 0
        for i, data in enumerate(self.resolve_images(image_refs), 1):
            try:
                mime = image_mime(data)
            except ImageGenerationError as exc:
                raise ImageGenerationError(f"图 {i}：{exc}") from None
            total += len(data)
            if total > MAX_INPUT_TOTAL or i > len(image_refs):
                raise ImageGenerationError("参考图总量超限，请减少图片后重新发起。")
            result.append((data, mime))
        if len(result) != len(image_refs):
            raise ImageGenerationError("部分参考图不可用，请重新选择。")
        return result

    def _read_response(self, response: httpx.Response, started: float, *, editing: bool) -> list | None:
        limit = MAX_RESPONSE_BYTES if response.is_success else 64 * 1024
        data = bytearray()
        for chunk in response.iter_bytes():
            if time.monotonic() - started > 180:
                raise ImageOutcomeUnknown("Image service request timed out. 请先核实结果，勿自动重试。")
            if len(data) + len(chunk) > limit:
                if not response.is_success:
                    break  # Error bodies are optional; preserve the HTTP status.
                raise ImageGenerationError("Image service response exceeds the size limit.")
            data.extend(chunk)
        try:
            payload = json.loads(data)
        except ValueError:
            payload = None
        error = payload.get("error") if isinstance(payload, dict) else None
        items = payload.get("data") if isinstance(payload, dict) else None
        if not response.is_success or (editing and (error or not items)):
            details = [f"HTTP {response.status_code}"]
            for label, value in (
                ("code", error.get("code") if isinstance(error, dict) else None),
                ("request_id", response.headers.get("x-request-id") or response.headers.get("x-tt-logid")),
            ):
                if (
                    isinstance(value, str)
                    and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", value)
                    and self.image_config["openai_api_key"] not in value
                ):
                    details.append(f"{label}={value}")
            if editing:
                raise ImageEditRejected(
                    f"参考图编辑请求失败（/images/edits，{', '.join(details)}）。"
                    "请确认图像服务和模型支持图片编辑及所选图片的数量和格式。"
                )
            raise ImageGenerationError(f"Image service rejected the request ({'; '.join(details)}).")
        return items

    def _results(self, items: list | None) -> str:
        try:
            if not isinstance(items, list) or not items or len(items) > 32:
                raise ValueError
            images = []
            total = 0
            for item in items:
                url = item.get("url")
                if url:
                    parsed = urlsplit(url)
                    if (
                        parsed.scheme not in ("http", "https")
                        or not parsed.hostname
                        or parsed.username
                        or parsed.password
                        or any(c.isspace() for c in url)
                        or self.image_config["openai_api_key"] in url
                    ):
                        raise ValueError
                    if self.save_images is None:
                        images.append(quote(url, safe=":/?&=%#+@!$;,~*'[]"))
                        continue
                    if not self.fetch_image or parsed.scheme != "https":
                        raise ValueError
                    data = self.fetch_image(url)
                else:
                    encoded = item["b64_json"]
                    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
                        raise ValueError
                    data = base64.b64decode(encoded, validate=True)
                total += len(data)
                if total > MAX_RESPONSE_BYTES:
                    raise ValueError
                images.append((data, image_mime(data, source=False)))
        except (ValueError, TypeError, KeyError, AttributeError, OSError, Image.DecompressionBombError):
            logger.warning("Image service returned an invalid image response")
            raise ImageGenerationError("Image service returned no valid images.") from None
        if self.save_images is not None:
            try:
                return self.save_images(images)
            except Exception:
                raise ImageGenerationError("成图保存失败，请先核实结果，勿自动重试。") from None
        links = []
        for image in images:
            if isinstance(image, tuple):
                if self.upload_image is None:
                    raise ImageGenerationError("Image storage is unavailable.")
                try:
                    image = self.upload_image(*image)
                except Exception as error:
                    logger.warning("Image storage failed (%s)", type(error).__name__)
                    raise ImageGenerationError("Image storage failed.") from None
            links.append(f"![image {len(links) + 1}]({image})")
        return "\n".join(links)

    def _run(self, query: str, image_refs=OMITTED, **kwargs) -> str:
        return self.generate(query, self.prepare(query, image_refs))

    def generate(self, query: str, images: list[tuple[bytes, str]]) -> str:
        conf = self.image_config
        fields = {"model": conf["model"], "prompt": query}
        payload = {"json": fields}
        if images:
            parts = [
                ("image[]", (f"image-{i}.{EXTENSIONS[mime]}", data, mime)) for i, (data, mime) in enumerate(images, 1)
            ]
            payload = {"data": fields, "files": parts}
        try:
            started = time.monotonic()
            with httpx.Client(
                timeout=httpx.Timeout(180, connect=10), proxy=conf["openai_proxy"] or None, trust_env=False
            ) as client:
                with client.stream(
                    "POST",
                    conf["openai_api_base"] + ("/images/edits" if images else "/images/generations"),
                    headers={"Authorization": f"Bearer {conf['openai_api_key']}"},
                    **payload,
                ) as response:
                    items = self._read_response(response, started, editing=bool(images))
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, httpx.InvalidURL):
            raise ImageNotSubmitted("图像服务连接失败，本次未提交。请检查配置后重试。") from None
        except httpx.TimeoutException:
            logger.warning("Image service timed out")
            raise ImageOutcomeUnknown("Image service request timed out. 请先核实结果，勿自动重试。") from None
        except (httpx.HTTPError, ValueError) as error:
            if isinstance(error, ImageGenerationError):
                raise
            logger.warning("Image service request failed (%s)", type(error).__name__)
            raise ImageOutcomeUnknown("Image service request failed. 请先核实结果，勿自动重试。") from None
        return self._results(items)

    async def _arun(self, query: str, **kwargs) -> str:
        return await asyncio.to_thread(self._run, query, **kwargs)


def build_image_generation_tool(
    *,
    name: str = "image_generation",
    upload_image=None,
    resolve_images=None,
    save_images=None,
    fetch_image=None,
    **config,
) -> ImageGenerationTool:
    return ImageGenerationTool(
        name=name,
        image_config=normalize_image_config(config),
        upload_image=upload_image,
        resolve_images=resolve_images,
        save_images=save_images,
        fetch_image=fetch_image,
    )
