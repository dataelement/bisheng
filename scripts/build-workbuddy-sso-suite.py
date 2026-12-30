"""Build a separate WorkBuddy test suite that uses a managed connector."""

import argparse
import json
import re
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


OLD_ID = "cofco-seedmind-expert"
TEST_ID = "cofco-seedmind-workbuddy-sso-test"
UPLOAD_GUIDE = "skills/_internal/seedmind-manage/references/large-upload.md"
OMIT = {".mcp.json", "mcp.json", "CONNECTORS.md", "WORKBUDDY.md", "企业版安装说明.md"}


def build(source: Path, output: Path, connector: str) -> None:
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", connector):
        raise ValueError("Use the enterprise connector source identifier")
    with ZipFile(source) as archive:
        entries = [entry for entry in archive.infolist() if not entry.is_dir()]
        names = [entry.filename for entry in entries]
        if len(names) != len({name.casefold() for name in names}):
            raise ValueError("Duplicate suite paths")
        if any(
            PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts or "\\" in name or ":" in name
            for name in names
        ):
            raise ValueError("Unexpected suite path")
        manifest = json.loads(archive.read("plugin.json"))
        if manifest.get("name") != OLD_ID or manifest.get("mcpServers") != "./mcp.json":
            raise ValueError("Unexpected base suite manifest")
        old_servers = json.loads(archive.read("mcp.json"))["mcpServers"]
        old_host = urlsplit(old_servers["seedmind"]["url"]).hostname
        if not old_host:
            raise ValueError("Base suite MCP hostname is missing")
        manifest.pop("mcpServers")
        manifest.update(
            name=TEST_ID,
            plugin=TEST_ID,
            agentName=TEST_ID,
            agents=[f"./agents/{TEST_ID}.md"],
            dependencies={"connectors": [connector]},
        )
        if isinstance(manifest.get("displayName"), dict):
            manifest["displayName"] = {
                lang: f"{label} ({'企业免登测试' if lang == 'zh' else 'SSO test'})"
                for lang, label in manifest["displayName"].items()
            }

        payload = {}
        for name in names:
            if name in OMIT or name == "plugin.json" or name.startswith("references/"):
                continue
            data = archive.read(name)
            if name == f"agents/{OLD_ID}.md":
                name = f"agents/{TEST_ID}.md"
                data = data.replace(f"name: {OLD_ID}".encode(), f"name: {TEST_ID}".encode(), 1)
                agent = data.decode("utf-8")
                start = "## 连接 WorkBuddy"
                end = "## 输出要求"
                if agent.count(start) != 1 or agent.count(end) != 1 or agent.index(start) >= agent.index(end):
                    raise ValueError("Unexpected base agent connection instructions")
                managed_instructions = (
                    f"{start}\n\n"
                    f"使用企业管理员已分发的知源免登连接器 `{connector}`。"
                    "使用当前员工的 WorkBuddy 企业登录态，由平台传递短期凭据。\n\n"
                    "只调用当前会话实际发现的知识库工具，并使用实际工具名。"
                    "连接不可用时停止业务调用，请管理员核对套件绑定和员工权限。"
                    "不请求、填写或回显令牌。\n\n"
                )
                data = (agent[:agent.index(start)] + managed_instructions + agent[agent.index(end):]).encode("utf-8")
            if name == UPLOAD_GUIDE:
                data = re.sub(
                    rb"--origin https?://[^\s`]+",
                    b"--origin <upload_origin>",
                    data,
                )
                data = (
                    "大文件上传仅使用本次凭证签发返回的 upload_origin。"
                    "缺失或与测试网关不一致时停止上传。\n\n"
                ).encode() + data
            payload[name] = data
        payload["plugin.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode()
        payload["企业版安装说明.md"] = (
            "# WorkBuddy 企业免登测试包\n\n"
            f"测试管理员配置并分发企业连接器 `{connector}`，其中认证类型为自建应用免授权。\n"
            "本包只用于隔离测试。原 OAuth 套件可以同时安装。\n"
        ).encode()
        if any(old_host.encode() in data for data in payload.values()):
            raise ValueError("Base MCP hostname remains in the derived suite")

    with ZipFile(output, mode="x", compression=ZIP_DEFLATED) as archive:
        for name, data in sorted(payload.items()):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            archive.writestr(info, data)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--connector-source", required=True)
    args = parser.parse_args()
    build(args.source, args.output, args.connector_source)


if __name__ == "__main__":
    main()
