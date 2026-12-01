import tempfile
from abc import abstractmethod
from functools import cached_property

from bisheng.api.v1.schemas import FileProcessBase
from bisheng.common.errcode.knowledge import KnowledgeFileChunkMaxError, KnowledgeFileNotSupportedError
from bisheng.common.services.config_service import settings
from bisheng.knowledge.domain.models.knowledge_file import ParseType
from bisheng.knowledge.rag.pipeline.base import BasePipeline, NormalPipeline
from bisheng.knowledge.rag.pipeline.loader.base import BaseBishengLoader
from bisheng.knowledge.rag.pipeline.loader.etl4lm import Etl4lmLoader
from bisheng.knowledge.rag.pipeline.loader.excel import ExcelLoader
from bisheng.knowledge.rag.pipeline.loader.hierarchical import HierarchicalMarkdownLoader, HierarchicalWordLoader
from bisheng.knowledge.rag.pipeline.loader.html import BishengHtmlLoader
from bisheng.knowledge.rag.pipeline.loader.media import BishengMediaLoader
from bisheng.knowledge.rag.pipeline.loader.mineru import MineruLoader
from bisheng.knowledge.rag.pipeline.loader.paddle_ocr import PaddleOcrLoader
from bisheng.knowledge.rag.pipeline.loader.pdf import LocalPdfLoader
from bisheng.knowledge.rag.pipeline.loader.ppt import BishengPptLoader
from bisheng.knowledge.rag.pipeline.loader.txt import BishengTextLoader
from bisheng.knowledge.rag.pipeline.loader.word import BishengWordLoader
from bisheng.knowledge.rag.pipeline.loader.x_create import XinChuangFormatterLoader
from bisheng.knowledge.rag.pipeline.types import PipelineConfig, PipelineResult

FileExtensionMap = {
    "xlsx": {"loader": "_init_excel_loader", "transformers": "_init_excel_transformers"},
    "csv": {"loader": "_init_excel_loader", "transformers": "_init_excel_transformers"},
    "xls": {"loader": "_init_excel_loader", "transformers": "_init_excel_transformers"},
    "et": {"loader": "_init_xcreate_loader", "transformers": "_init_excel_transformers"},
    "txt": {"loader": "_init_txt_loader", "transformers": "_init_common_transformers"},
    "md": {"loader": "_init_txt_loader", "transformers": "_init_common_transformers"},
    "html": {"loader": "_init_html_loader", "transformers": "_init_common_transformers"},
    "htm": {"loader": "_init_html_loader", "transformers": "_init_common_transformers"},
    "doc": {"loader": "_init_word_loader", "transformers": "_init_common_transformers"},
    "docx": {"loader": "_init_word_loader", "transformers": "_init_common_transformers"},
    "wps": {"loader": "_init_xcreate_loader", "transformers": "_init_common_transformers"},
    "ppt": {"loader": "_init_ppt_loader", "transformers": "_init_common_transformers"},
    "pptx": {"loader": "_init_ppt_loader", "transformers": "_init_common_transformers"},
    "dps": {"loader": "_init_xcreate_loader", "transformers": "_init_common_transformers"},
    "pdf": {"loader": "_init_pdf_loader", "transformers": "_init_common_transformers"},
    "png": {"loader": "_init_image_loader", "transformers": "_init_common_transformers"},
    "jpg": {"loader": "_init_image_loader", "transformers": "_init_common_transformers"},
    "jpeg": {"loader": "_init_image_loader", "transformers": "_init_common_transformers"},
    "bmp": {"loader": "_init_image_loader", "transformers": "_init_common_transformers"},
    "mp3": {"loader": "_init_audio_loader", "transformers": "_init_common_transformers"},
    "wav": {"loader": "_init_audio_loader", "transformers": "_init_common_transformers"},
    "m4a": {"loader": "_init_audio_loader", "transformers": "_init_common_transformers"},
    "aac": {"loader": "_init_audio_loader", "transformers": "_init_common_transformers"},
    "flac": {"loader": "_init_audio_loader", "transformers": "_init_common_transformers"},
    "ogg": {"loader": "_init_audio_loader", "transformers": "_init_common_transformers"},
    "mp4": {"loader": "_init_video_loader", "transformers": "_init_common_transformers"},
    "mov": {"loader": "_init_video_loader", "transformers": "_init_common_transformers"},
    "avi": {"loader": "_init_video_loader", "transformers": "_init_common_transformers"},
    "mkv": {"loader": "_init_video_loader", "transformers": "_init_common_transformers"},
    "webm": {"loader": "_init_video_loader", "transformers": "_init_common_transformers"},
}


class BaseFilePipeline(BasePipeline):
    hierarchical_file_exts = {"md", "doc", "docx"}
    ppt_page_split_exts = {"ppt", "pptx"}

    def __init__(self, invoke_user_id: int, file_name: str, file_rule: FileProcessBase, **kwargs):
        super().__init__(**kwargs)
        self.invoke_user_id = invoke_user_id
        self.file_name = file_name
        self.file_split_rule = file_rule
        self.max_chunk_chars = settings.get_knowledge().chunking.max_chunk_chars
        if self.file_split_rule.chunk_size and self.file_split_rule.chunk_size > self.max_chunk_chars:
            raise KnowledgeFileChunkMaxError(
                msg=f"chunk_size cannot exceed the system limit of {self.max_chunk_chars} characters"
            )
        if self.file_split_rule.max_chunk_size and self.file_split_rule.max_chunk_size > self.max_chunk_chars:
            raise KnowledgeFileChunkMaxError(
                msg=f"max_chunk_size cannot exceed the system limit of {self.max_chunk_chars} characters"
            )

        self.local_file_path: str | None = getattr(self, "local_file_path", None)
        self.tmp_dir: str | None = getattr(self, "tmp_dir", None)
        self.loader = None
        self.transformers = None

    @cached_property
    def file_extension(self):
        if self.file_name:
            return self.file_name.split(".")[-1].lower()
        else:
            return None

    @cached_property
    def split_mode(self) -> str:
        split_mode = self.file_split_rule.split_mode or "auto"
        if split_mode == "hierarchical" and self.file_extension not in self.hierarchical_file_exts:
            return "auto"
        return split_mode

    def should_use_hierarchical_split(self) -> bool:
        return self.split_mode == "hierarchical" and self.file_extension in self.hierarchical_file_exts

    def should_use_ppt_page_split(self) -> bool:
        return self.split_mode == "auto" and self.file_extension in self.ppt_page_split_exts

    def get_splitter_kwargs(self) -> dict:
        chunk_overlap = self.file_split_rule.chunk_overlap
        if self.split_mode == "auto" and "chunk_overlap" not in self.file_split_rule.model_fields_set:
            chunk_overlap = 0

        return {
            "separator": self.file_split_rule.separator,
            "separator_rule": self.file_split_rule.separator_rule,
            "chunk_size": self.file_split_rule.chunk_size,
            "chunk_overlap": chunk_overlap,
            "max_chunk_limit": self.max_chunk_chars,
        }

    @property
    @abstractmethod
    def file_metadata(self) -> dict:
        pass

    def prepare_local_file(self):
        """Override to download file if not already present."""
        pass

    def run(self, config: PipelineConfig = None) -> PipelineResult:
        with tempfile.TemporaryDirectory() as tmp_dir:
            try:
                file_process_config = FileExtensionMap.get(self.file_extension)
                if not file_process_config:
                    raise KnowledgeFileNotSupportedError()

                self.tmp_dir = tmp_dir
                self.prepare_local_file()

                # init loader and transformers
                loader_func = file_process_config.get("loader")
                transformers_func = file_process_config.get("transformers")
                loader = getattr(self, loader_func)()
                self.loader = loader
                from bisheng.common.errcode.attachment import mark_attachment_loader

                mark_attachment_loader(loader)
                transformers = getattr(self, transformers_func)() if transformers_func else []
                self.transformers = transformers
                pipeline = NormalPipeline(loader=loader, transformers=transformers, vector_store=self.vector_store)
                return pipeline.run(config)
            except Exception as error:
                # Runs before the temporary directory is cleaned up so subclasses
                # can inspect the downloaded original. The hook must either raise
                # a clearer business error or leave the original exception intact.
                self.on_parse_failure(error)
                raise

    def on_parse_failure(self, error: BaseException) -> None:
        """Hook for subclasses that need the original file after a parse failure."""
        return None

    def _get_loader_common_params(self) -> dict:
        return {
            "file_path": self.local_file_path,
            "file_metadata": self.file_metadata,
            "file_extension": self.file_extension,
            "tmp_dir": self.tmp_dir,
            "image_object_dir": self._get_image_object_dir(),
        }

    def _get_image_object_dir(self) -> str | None:
        """MinIO object dir (relative to bucket) where loader uploads extracted images.

        Returning None keeps the loader writing local file paths and disables the
        bbox-aligned upload path — appropriate for transient pipelines that have no
        durable document_id (e.g., temp parsing).
        """
        return None

    def _init_excel_loader(self) -> BaseBishengLoader:
        return ExcelLoader(
            **self._get_loader_common_params(),
            header_rows=[
                self.file_split_rule.excel_rule.header_start_row,
                self.file_split_rule.excel_rule.header_end_row,
            ],
            data_rows=self.file_split_rule.excel_rule.slice_length,
            append_header=self.file_split_rule.excel_rule.append_header,
            max_chunk_chars=self.max_chunk_chars,
        )

    def _init_txt_loader(self) -> BaseBishengLoader:
        if self.should_use_hierarchical_split():
            return HierarchicalMarkdownLoader(
                **self._get_loader_common_params(),
            )
        return BishengTextLoader(
            **self._get_loader_common_params(),
        )

    def _init_html_loader(self) -> BaseBishengLoader:
        return BishengHtmlLoader(
            **self._get_loader_common_params(),
        )

    def _init_word_loader(self) -> BaseBishengLoader:
        if self.should_use_hierarchical_split():
            return HierarchicalWordLoader(
                **self._get_loader_common_params(), retain_images=self.file_split_rule.retain_images == 1
            )
        return BishengWordLoader(
            **self._get_loader_common_params(), retain_images=self.file_split_rule.retain_images == 1
        )

    def _init_ppt_loader(self) -> BaseBishengLoader:
        return BishengPptLoader(
            **self._get_loader_common_params(),
            retain_images=self.file_split_rule.retain_images == 1,
            page_chunk_mode=self.should_use_ppt_page_split(),
        )

    def _init_xcreate_loader(self) -> BaseBishengLoader:
        return XinChuangFormatterLoader(
            **self._get_loader_common_params(),
            retain_images=self.file_split_rule.retain_images == 1,
            header_rows=[
                self.file_split_rule.excel_rule.header_start_row,
                self.file_split_rule.excel_rule.header_end_row,
            ],
            data_rows=self.file_split_rule.excel_rule.slice_length,
            append_header=self.file_split_rule.excel_rule.append_header,
            max_chunk_chars=self.max_chunk_chars,
        )

    def _init_pdf_loader(self) -> BaseBishengLoader:
        knowledge_conf = settings.get_knowledge()
        if knowledge_conf.loader_provider == ParseType.ETL4LM.value and knowledge_conf.etl4lm.url:
            if hasattr(self, "db_file") and self.db_file:
                self.db_file.parse_type = ParseType.ETL4LM.value
            return Etl4lmLoader(
                **self._get_loader_common_params(),
                filter_page_header_footer=self.file_split_rule.filter_page_header_footer == 1,
                retain_images=self.file_split_rule.retain_images == 1,
                **knowledge_conf.etl4lm.model_dump(),
            )
        elif knowledge_conf.loader_provider == ParseType.MINERU.value and knowledge_conf.mineru.url:
            if hasattr(self, "db_file") and self.db_file:
                self.db_file.parse_type = ParseType.MINERU.value
            return MineruLoader(
                **self._get_loader_common_params(),
                filter_page_header_footer=self.file_split_rule.filter_page_header_footer == 1,
                **knowledge_conf.mineru.model_dump(),
            )
        elif knowledge_conf.loader_provider == ParseType.PADDLE_OCR.value and knowledge_conf.paddle_ocr.url:
            if hasattr(self, "db_file") and self.db_file:
                self.db_file.parse_type = ParseType.PADDLE_OCR.value
            return PaddleOcrLoader(
                **self._get_loader_common_params(),
                filter_page_header_footer=self.file_split_rule.filter_page_header_footer == 1,
                **knowledge_conf.paddle_ocr.model_dump(),
            )
        return LocalPdfLoader(
            **self._get_loader_common_params(),
            retain_images=self.file_split_rule.retain_images == 1,
        )

    def _init_image_loader(self) -> BaseBishengLoader:
        pdf_loader = self._init_pdf_loader()
        if isinstance(pdf_loader, LocalPdfLoader):
            from bisheng.common.errcode.attachment import mark_attachment_loader

            mark_attachment_loader(pdf_loader)
            raise KnowledgeFileNotSupportedError()
        return pdf_loader

    def _init_audio_loader(self) -> BaseBishengLoader:
        return BishengMediaLoader(
            **self._get_loader_common_params(),
            knowledge_file=getattr(self, "db_file", None),
            media_kind="audio",
        )

    def _init_video_loader(self) -> BaseBishengLoader:
        return BishengMediaLoader(
            **self._get_loader_common_params(),
            knowledge_file=getattr(self, "db_file", None),
            media_kind="video",
        )
