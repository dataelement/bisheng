import json
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from langchain_classic.docstore.document import Document

from bisheng.citation.domain.models.message_citation import MessageCitation, MessageCitationRelation
from bisheng.citation.domain.repositories.interfaces.message_citation_repository import MessageCitationRepository
from bisheng.citation.domain.schemas.citation_schema import (
    ArticleCitationItemSchema,
    ArticleCitationPayloadSchema,
    CitationRegistryItemSchema,
    CitationSourcePayload,
    CitationType,
    RagCitationItemSchema,
    RagCitationPayloadSchema,
    TempCitationItemSchema,
    TempCitationPayloadSchema,
    WebCitationItemSchema,
    WebCitationPayloadSchema,
)
from bisheng.knowledge.domain.models.knowledge import KnowledgeDao
from bisheng.knowledge.domain.models.knowledge_file import KnowledgeFileDao


class CitationRegistryService:
    """Build and persist normalized citation registry items."""

    RAG_PREFIX = "knowledgesearch_"
    WEB_PREFIX = "websearch_"
    ARTICLE_PREFIX = "articlesearch_"
    TEMP_PREFIX = "tempsearch_"
    ID_SUFFIX_LENGTH = 8

    def __init__(self, repository: MessageCitationRepository):
        self.repository = repository

    @classmethod
    def generate_rag_citation_id(cls) -> str:
        """Generate a stable-format RAG citation identifier."""
        return f"{cls.RAG_PREFIX}{uuid.uuid4().hex[: cls.ID_SUFFIX_LENGTH]}"

    @classmethod
    def generate_web_citation_id(cls) -> str:
        """Generate a stable-format web citation identifier."""
        return f"{cls.WEB_PREFIX}{uuid.uuid4().hex[: cls.ID_SUFFIX_LENGTH]}"

    @classmethod
    def generate_article_citation_id(cls) -> str:
        """Generate a stable-format channel-article citation identifier."""
        return f"{cls.ARTICLE_PREFIX}{uuid.uuid4().hex[: cls.ID_SUFFIX_LENGTH]}"

    @classmethod
    def generate_temp_citation_id(cls) -> str:
        """Generate a stable-format temporary-knowledge-base citation identifier."""
        return f"{cls.TEMP_PREFIX}{uuid.uuid4().hex[: cls.ID_SUFFIX_LENGTH]}"

    @staticmethod
    def normalize_url(url: str) -> str:
        """Normalize a URL for citation identity and persistence."""
        if not url:
            return ""

        parts = urlsplit(url.strip())
        scheme = (parts.scheme or "https").lower()
        netloc = parts.netloc.lower()
        path = parts.path or "/"
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")
        return urlunsplit((scheme, netloc, path, parts.query, ""))

    @staticmethod
    def _parse_optional_int(value: Any) -> int | None:
        """Convert a loose numeric value to int when possible."""
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _parse_optional_text(value: Any) -> str | None:
        """Convert a loose value to string when possible."""
        if value in (None, ""):
            return None
        return str(value)

    @staticmethod
    def _dump_source_payload(payload: CitationSourcePayload) -> dict[str, Any]:
        """Serialize source payload for persistence."""
        return payload.model_dump(exclude_none=False)

    @classmethod
    def dump_source_payload(cls, payload: CitationSourcePayload) -> dict[str, Any]:
        """Serialize source payload for external persistence callers."""
        return cls._dump_source_payload(payload)

    @staticmethod
    def build_item_key(citation_id: str, item_id: str) -> str:
        """Build a stable flattened key for one citation item."""
        return f"{citation_id}:{item_id}"

    @staticmethod
    def _load_source_payload(citation_type: str, source_payload: dict[str, Any]) -> dict[str, Any]:
        """Validate persisted source payload before returning it."""
        if citation_type == CitationType.RAG.value:
            return RagCitationPayloadSchema.model_validate(source_payload).model_dump(exclude_none=False)
        if citation_type == CitationType.ARTICLE.value:
            return ArticleCitationPayloadSchema.model_validate(source_payload).model_dump(exclude_none=False)
        if citation_type == CitationType.TEMP.value:
            return TempCitationPayloadSchema.model_validate(source_payload).model_dump(exclude_none=False)
        return WebCitationPayloadSchema.model_validate(source_payload).model_dump(exclude_none=False)

    @classmethod
    def _parse_metadata(cls, document: Document) -> dict[str, Any]:
        """Return a normalized metadata dictionary for a retrieved document."""
        return document.metadata or {}

    @classmethod
    def _extract_rag_chunk_id(cls, metadata: dict[str, Any]) -> str | None:
        """Extract a stable chunk identifier from common retrieval metadata fields."""
        return cls._parse_optional_text(metadata.get("id") or metadata.get("chunk_id") or metadata.get("pk"))

    @classmethod
    def _extract_rag_document_name(cls, metadata: dict[str, Any]) -> str | None:
        """Extract a stable document display name from common retrieval metadata fields."""
        return cls._parse_optional_text(
            metadata.get("document_name") or metadata.get("file_name") or metadata.get("name") or metadata.get("source")
        )

    @classmethod
    def _extract_rag_file_type(cls, metadata: dict[str, Any]) -> str | None:
        """Extract a file type, falling back to the document name suffix when needed."""
        file_type = cls._parse_optional_text(
            metadata.get("file_type")
            or metadata.get("document_type")
            or metadata.get("suffix")
            or metadata.get("mime_type")
        )
        if file_type:
            return file_type.lstrip(".").lower()

        document_name = cls._extract_rag_document_name(metadata)
        if not document_name:
            return None

        suffix = Path(document_name).suffix
        if not suffix:
            return None
        return suffix.lstrip(".").lower() or None

    @classmethod
    def _extract_rag_bbox(cls, metadata: dict[str, Any]) -> str | None:
        """Extract bbox metadata and drop empty placeholder payloads."""
        bbox = cls._parse_optional_text(metadata.get("bbox"))
        if not bbox:
            return None

        try:
            parsed_bbox = json.loads(bbox)
        except (TypeError, ValueError):
            return bbox

        if isinstance(parsed_bbox, dict):
            normalized_bbox = {key: value for key, value in parsed_bbox.items() if value not in (None, "", [], {})}
            if not normalized_bbox:
                return None
            return json.dumps(normalized_bbox, ensure_ascii=False)

        if parsed_bbox in (None, "", [], {}):
            return None
        return bbox

    @classmethod
    def _build_rag_chunk_item(cls, document: Document) -> RagCitationItemSchema:
        """Build a grouped chunk payload item from a retrieved document."""
        metadata = cls._parse_metadata(document)
        chunk_id = cls._extract_rag_chunk_id(metadata)
        chunk_index = cls._parse_optional_int(metadata.get("chunk_index"))
        if chunk_index is not None:
            item_id = str(chunk_index)
        elif chunk_id:
            item_id = chunk_id
        else:
            item_id = str(uuid.uuid4())
        return RagCitationItemSchema(
            itemId=item_id,
            chunkId=chunk_id,
            chunkIndex=chunk_index,
            content=document.page_content or None,
            bbox=cls._extract_rag_bbox(metadata),
            page=cls._parse_optional_int(metadata.get("page")),
        )

    @classmethod
    def _build_rag_grouping_key(cls, document: Document, index: int) -> str:
        """Build a grouping key that avoids merging unrelated documents."""
        metadata = cls._parse_metadata(document)
        document_id = cls._parse_optional_int(metadata.get("document_id") or metadata.get("file_id"))
        if document_id not in (None, 0):
            return f"document:{document_id}"

        fallback_metadata = {
            "document_name": cls._extract_rag_document_name(metadata),
            "knowledge_id": cls._parse_optional_int(metadata.get("knowledge_id")),
            "file_type": cls._extract_rag_file_type(metadata),
            "source_url": cls._parse_optional_text(
                (metadata.get("user_metadata") or {}).get("url") or metadata.get("source_url")
            ),
            "upload_time": cls._parse_optional_int(metadata.get("upload_time")),
        }
        normalized_metadata = {key: value for key, value in fallback_metadata.items() if value not in (None, "")}
        if normalized_metadata:
            return f"metadata:{json.dumps(normalized_metadata, sort_keys=True, ensure_ascii=False)}"

        return f"fallback:{index}"

    @classmethod
    def _build_rag_payload(cls, documents: list[Document]) -> RagCitationPayloadSchema:
        """Build a grouped RAG payload for all chunks in one file."""
        return cls._build_rag_payload_with_knowledge_names(documents=documents, knowledge_names={})

    @classmethod
    def _load_knowledge_names(cls, documents: list[Document]) -> dict[int, str]:
        """Load knowledge display names in batch for retrieved documents."""
        knowledge_ids = {
            knowledge_id
            for document in documents
            for knowledge_id in [cls._parse_optional_int(cls._parse_metadata(document).get("knowledge_id"))]
            if knowledge_id is not None
        }
        if not knowledge_ids:
            return {}

        knowledges = KnowledgeDao.get_list_by_ids(sorted(knowledge_ids))
        return {
            knowledge.id: knowledge.name
            for knowledge in knowledges
            if getattr(knowledge, "id", None) is not None and getattr(knowledge, "name", None)
        }

    @classmethod
    def _load_folder_paths(cls, documents: list[Document]) -> dict[int, list[str]]:
        """Map each retrieved document id to its folder names, root first.

        Lets the reference panel tell apart same-named files in different folders.
        """
        knowledge_by_document: dict[int, int | None] = {}
        for document in documents:
            metadata = cls._parse_metadata(document)
            document_id = cls._parse_optional_int(metadata.get("document_id") or metadata.get("file_id"))
            if document_id is not None:
                knowledge_by_document[document_id] = cls._parse_optional_int(metadata.get("knowledge_id"))
        if not knowledge_by_document:
            return {}
        files = KnowledgeFileDao.get_file_by_ids(sorted(knowledge_by_document))
        # Only trust rows from the same knowledge base: a QA hit's document id is not a knowledgefile id.
        folder_ids_by_file = {
            file.id: [int(part) for part in (file.file_level_path or "").split("/") if part.isdigit()]
            for file in files
            if file.knowledge_id == knowledge_by_document.get(file.id)
        }
        folder_ids = sorted({folder_id for ids in folder_ids_by_file.values() for folder_id in ids})
        folder_names = {folder.id: folder.file_name for folder in KnowledgeFileDao.get_file_by_ids(folder_ids)}
        return {
            file_id: [folder_names[folder_id] for folder_id in ids if folder_names.get(folder_id)]
            for file_id, ids in folder_ids_by_file.items()
        }

    @classmethod
    def _build_rag_payload_with_knowledge_names(
        cls,
        documents: list[Document],
        knowledge_names: dict[int, str],
        folder_paths: dict[int, list[str]] | None = None,
    ) -> RagCitationPayloadSchema:
        """Build a grouped RAG payload for all chunks in one file."""
        if not documents:
            return RagCitationPayloadSchema(items=[])

        first_metadata = cls._parse_metadata(documents[0])
        knowledge_id = cls._parse_optional_int(first_metadata.get("knowledge_id"))
        document_id = cls._parse_optional_int(first_metadata.get("document_id") or first_metadata.get("file_id"))
        document_name = cls._extract_rag_document_name(first_metadata)
        file_type = cls._extract_rag_file_type(first_metadata)
        knowledge_name = cls._parse_optional_text(
            first_metadata.get("knowledge_name")
            or first_metadata.get("knowledgeName")
            or first_metadata.get("knowledge")
        )
        if not knowledge_name and knowledge_id is not None:
            knowledge_name = cls._parse_optional_text(knowledge_names.get(knowledge_id))
        items = [cls._build_rag_chunk_item(document=document) for document in documents]
        first_item = items[0] if items else None

        return RagCitationPayloadSchema(
            knowledgeId=knowledge_id,
            knowledgeName=knowledge_name,
            fileType=file_type,
            documentId=document_id,
            documentName=document_name,
            folderPath=(folder_paths or {}).get(document_id) if document_id is not None else None,
            snippet=first_item.content if first_item else None,
            previewUrl=cls._parse_optional_text(first_metadata.get("preview_url") or first_metadata.get("previewUrl")),
            downloadUrl=cls._parse_optional_text(
                first_metadata.get("download_url") or first_metadata.get("downloadUrl")
            ),
            sourceUrl=cls._parse_optional_text(
                (first_metadata.get("user_metadata") or {}).get("url") or first_metadata.get("source_url")
            ),
            items=items,
        )

    @classmethod
    def _flatten_rag_payload(
        cls,
        citation_id: str,
        payload: RagCitationPayloadSchema,
        access_scope: str = "per_user",
    ) -> list[CitationRegistryItemSchema]:
        """Flatten a grouped RAG payload into item-level registry entries."""
        registry_items: list[CitationRegistryItemSchema] = []
        for item in payload.items:
            item_payload = payload.model_copy(
                update={
                    "snippet": item.content,
                    "items": [item],
                }
            )
            registry_items.append(
                CitationRegistryItemSchema(
                    key=cls.build_item_key(citation_id, item.itemId),
                    citationId=citation_id,
                    type=CitationType.RAG,
                    itemId=item.itemId,
                    accessScope=access_scope,
                    sourcePayload=item_payload,
                )
            )
        return registry_items

    @classmethod
    def _group_rag_flat_items(
        cls,
        items: list[CitationRegistryItemSchema],
    ) -> CitationRegistryItemSchema:
        """Rebuild one grouped RAG registry item from flattened records."""
        first_item = items[0]
        payloads = [RagCitationPayloadSchema.model_validate(item.sourcePayload) for item in items]
        chunk_items: list[RagCitationItemSchema] = []
        for payload in payloads:
            chunk_items.extend(payload.items)
        grouped_payload = payloads[0].model_copy(
            update={
                "snippet": chunk_items[0].content if chunk_items else payloads[0].snippet,
                "items": chunk_items,
            }
        )
        return CitationRegistryItemSchema(
            citationId=first_item.citationId,
            type=CitationType.RAG,
            accessScope=first_item.accessScope,
            sourcePayload=grouped_payload,
        )

    @classmethod
    def build_rag_registry(
        cls,
        documents: list[Document],
    ) -> list[CitationRegistryItemSchema]:
        """Build flattened registry items from retrieved RAG documents."""
        if not documents:
            return []

        knowledge_names = cls._load_knowledge_names(documents)
        folder_paths = cls._load_folder_paths(documents)
        grouped_documents: OrderedDict[str, list[Document]] = OrderedDict()
        for index, document in enumerate(documents):
            grouping_id = cls._build_rag_grouping_key(document, index)
            grouped_documents.setdefault(grouping_id, []).append(document)

        registry_items: list[CitationRegistryItemSchema] = []
        for grouped_docs in grouped_documents.values():
            citation_id = cls.generate_rag_citation_id()
            payload = cls._build_rag_payload_with_knowledge_names(grouped_docs, knowledge_names, folder_paths)
            # F041: the retrieval stamps ``access_scope`` on each doc's metadata
            # ('shared' for toggle-OFF knowledge-space sources, else 'per_user').
            access_scope = (
                cls._parse_metadata(grouped_docs[0]).get("access_scope") if grouped_docs else None
            ) or "per_user"
            registry_items.extend(cls._flatten_rag_payload(citation_id, payload, access_scope=access_scope))
        return registry_items

    @classmethod
    def _build_web_item(
        cls,
        result: dict[str, Any],
        index: int = 0,
    ) -> WebCitationItemSchema:
        """Build a snippet-level payload item from a web search result."""
        return WebCitationItemSchema(
            itemId=cls.build_web_item_id(result=result, index=index),
            snippet=cls._parse_optional_text(result.get("snippet") or result.get("summary")),
            title=cls._parse_optional_text(result.get("title") or result.get("name")),
        )

    @classmethod
    def build_web_item_id(
        cls,
        result: dict[str, Any],
        index: int = 0,
    ) -> str:
        """Build the model-facing web citation item identifier."""
        for key in ("itemId", "snippetId"):
            item_id = cls._parse_optional_text(result.get(key))
            if item_id:
                return item_id
        return str(index + 1)

    @classmethod
    def _build_web_payload(
        cls,
        normalized_url: str,
        results: list[dict[str, Any]],
    ) -> WebCitationPayloadSchema:
        """Build a grouped web payload for all snippets in one page."""
        first_result = results[0]
        web_items = [cls._build_web_item(result=result, index=index) for index, result in enumerate(results)]
        first_item = web_items[0] if web_items else None
        return WebCitationPayloadSchema(
            url=normalized_url,
            title=cls._parse_optional_text(first_result.get("title") or first_result.get("name")),
            snippet=first_item.snippet if first_item else None,
            source=cls._parse_optional_text(
                first_result.get("source") or first_result.get("siteName") or first_result.get("site_name")
            ),
            siteIcon=cls._parse_optional_text(
                first_result.get("siteIcon") or first_result.get("faviconUrl") or first_result.get("favicon_url")
            ),
            datePublished=cls._parse_optional_text(
                first_result.get("datePublished") or first_result.get("publishedAt") or first_result.get("published_at")
            ),
            items=web_items,
        )

    @classmethod
    def _flatten_web_payload(
        cls,
        citation_id: str,
        payload: WebCitationPayloadSchema,
    ) -> list[CitationRegistryItemSchema]:
        """Flatten a grouped web payload into item-level registry entries."""
        registry_items: list[CitationRegistryItemSchema] = []
        for item in payload.items:
            item_payload = payload.model_copy(
                update={
                    "snippet": item.snippet,
                    "items": [item],
                }
            )
            registry_items.append(
                CitationRegistryItemSchema(
                    key=cls.build_item_key(citation_id, item.itemId),
                    citationId=citation_id,
                    type=CitationType.WEB,
                    itemId=item.itemId,
                    sourcePayload=item_payload,
                )
            )
        return registry_items

    @classmethod
    def _group_web_flat_items(
        cls,
        items: list[CitationRegistryItemSchema],
    ) -> CitationRegistryItemSchema:
        """Rebuild one grouped web registry item from flattened records."""
        first_item = items[0]
        payloads = [WebCitationPayloadSchema.model_validate(item.sourcePayload) for item in items]
        web_items: list[WebCitationItemSchema] = []
        for payload in payloads:
            web_items.extend(payload.items)
        grouped_payload = payloads[0].model_copy(
            update={
                "snippet": web_items[0].snippet if web_items else payloads[0].snippet,
                "items": web_items,
            }
        )
        return CitationRegistryItemSchema(
            citationId=first_item.citationId,
            type=CitationType.WEB,
            accessScope=first_item.accessScope,
            sourcePayload=grouped_payload,
        )

    @classmethod
    def build_web_registry(
        cls,
        results: list[dict[str, Any]],
    ) -> list[CitationRegistryItemSchema]:
        """Build flattened registry items from web search results."""
        if not results:
            return []

        grouped_results: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        for result in results:
            raw_url = cls._parse_optional_text(result.get("url") or result.get("link")) or ""
            normalized_url = cls.normalize_url(raw_url)
            grouped_results.setdefault(normalized_url, []).append(result)

        registry_items: list[CitationRegistryItemSchema] = []
        for normalized_url, grouped_page_results in grouped_results.items():
            citation_id = cls.generate_web_citation_id()
            payload = cls._build_web_payload(normalized_url, grouped_page_results)
            registry_items.extend(cls._flatten_web_payload(citation_id, payload))
        return registry_items

    @classmethod
    def build_article_registry(
        cls,
        article_doc_id: str,
        title: str | None = None,
        snippet: str | None = None,
        source_url: str | None = None,
        source_type: int | None = None,
    ) -> list[CitationRegistryItemSchema]:
        """Build the single registry entry for one channel article.

        Channel QA hands the model the whole article rather than retrieving
        chunks from it, so there is exactly one item and its ``itemId`` is
        fixed at "0" — nothing finer exists to address. ``articleDocId`` is the
        real locator; no knowledge-chunk id is ever synthesised (AC-02).
        """
        citation_id = cls.generate_article_citation_id()
        item = ArticleCitationItemSchema(itemId="0", snippet=snippet, title=title)
        payload = ArticleCitationPayloadSchema(
            articleDocId=article_doc_id,
            title=title,
            snippet=snippet,
            sourceUrl=source_url,
            sourceType=source_type,
            items=[item],
        )
        return [
            CitationRegistryItemSchema(
                key=cls.build_item_key(citation_id, item.itemId),
                citationId=citation_id,
                type=CitationType.ARTICLE,
                itemId=item.itemId,
                sourcePayload=payload,
            )
        ]

    @classmethod
    def _group_article_flat_items(
        cls,
        items: list[CitationRegistryItemSchema],
    ) -> CitationRegistryItemSchema:
        """Rebuild one grouped article registry item from flattened records."""
        first_item = items[0]
        payloads = [ArticleCitationPayloadSchema.model_validate(item.sourcePayload) for item in items]
        article_items: list[ArticleCitationItemSchema] = []
        for payload in payloads:
            article_items.extend(payload.items)
        grouped_payload = payloads[0].model_copy(
            update={
                "snippet": article_items[0].snippet if article_items else payloads[0].snippet,
                "items": article_items,
            }
        )
        return CitationRegistryItemSchema(
            citationId=first_item.citationId,
            type=CitationType.ARTICLE,
            accessScope=first_item.accessScope,
            sourcePayload=grouped_payload,
        )

    @classmethod
    def _extract_temp_document_id(cls, metadata: dict[str, Any]) -> str | None:
        """UUID string document id; refuse values that parse as int (those are RAG)."""
        raw = metadata.get("document_id") or metadata.get("file_id")
        text = cls._parse_optional_text(raw)
        if not text:
            return None
        if cls._parse_optional_int(text) is not None:
            return None
        return text

    @classmethod
    def _build_temp_chunk_item(cls, document: Document) -> TempCitationItemSchema:
        """Build a chunk payload item from a temporary-knowledge-base document."""
        metadata = cls._parse_metadata(document)
        chunk_id = cls._extract_rag_chunk_id(metadata)
        chunk_index = cls._parse_optional_int(metadata.get("chunk_index"))
        if chunk_index is not None:
            item_id = str(chunk_index)
        elif chunk_id:
            item_id = chunk_id
        else:
            item_id = str(uuid.uuid4())
        return TempCitationItemSchema(
            itemId=item_id,
            chunkId=chunk_id,
            chunkIndex=chunk_index,
            content=document.page_content or None,
            bbox=cls._extract_rag_bbox(metadata),
            page=cls._parse_optional_int(metadata.get("page")),
        )

    @classmethod
    def _build_temp_payload(cls, documents: list[Document]) -> TempCitationPayloadSchema:
        """Build a grouped temp payload for all chunks of one uploaded file."""
        first_metadata = cls._parse_metadata(documents[0]) if documents else {}
        document_id = cls._extract_temp_document_id(first_metadata) or str(uuid.uuid4())
        document_name = cls._extract_rag_document_name(first_metadata)
        file_type = cls._extract_rag_file_type(first_metadata)
        items = [cls._build_temp_chunk_item(document) for document in documents]
        first_item = items[0] if items else None
        return TempCitationPayloadSchema(
            documentId=document_id,
            documentName=document_name,
            fileType=file_type,
            objectName=cls._parse_optional_text(first_metadata.get("object_name") or first_metadata.get("objectName")),
            snippet=first_item.content if first_item else None,
            sourceUrl=cls._parse_optional_text(
                first_metadata.get("source_url") or first_metadata.get("file_path") or first_metadata.get("sourceUrl")
            ),
            items=items,
        )

    @classmethod
    def _flatten_temp_payload(
        cls,
        citation_id: str,
        payload: TempCitationPayloadSchema,
    ) -> list[CitationRegistryItemSchema]:
        """Flatten a grouped temp payload into item-level registry entries."""
        registry_items: list[CitationRegistryItemSchema] = []
        for item in payload.items:
            item_payload = payload.model_copy(
                update={
                    "snippet": item.content,
                    "items": [item],
                }
            )
            registry_items.append(
                CitationRegistryItemSchema(
                    key=cls.build_item_key(citation_id, item.itemId),
                    citationId=citation_id,
                    type=CitationType.TEMP,
                    itemId=item.itemId,
                    sourcePayload=item_payload,
                )
            )
        return registry_items

    @classmethod
    def _group_temp_flat_items(
        cls,
        items: list[CitationRegistryItemSchema],
    ) -> CitationRegistryItemSchema:
        """Rebuild one grouped temp registry item from flattened records."""
        first_item = items[0]
        payloads = [TempCitationPayloadSchema.model_validate(item.sourcePayload) for item in items]
        chunk_items: list[TempCitationItemSchema] = []
        for payload in payloads:
            chunk_items.extend(payload.items)
        grouped_payload = payloads[0].model_copy(
            update={
                "snippet": chunk_items[0].content if chunk_items else payloads[0].snippet,
                "items": chunk_items,
            }
        )
        return CitationRegistryItemSchema(
            citationId=first_item.citationId,
            type=CitationType.TEMP,
            accessScope=first_item.accessScope,
            sourcePayload=grouped_payload,
        )

    @classmethod
    def build_temp_registry(
        cls,
        documents: list[Document],
    ) -> list[CitationRegistryItemSchema]:
        """Build flattened registry items from temporary-knowledge-base documents.

        One uploaded file (one UUID ``document_id``) is one citation. Integers
        are never invented for documentId / knowledgeId.
        """
        if not documents:
            return []

        grouped_documents: OrderedDict[str, list[Document]] = OrderedDict()
        for index, document in enumerate(documents):
            document_id = cls._extract_temp_document_id(cls._parse_metadata(document))
            grouping_id = f"document:{document_id}" if document_id else f"fallback:{index}"
            grouped_documents.setdefault(grouping_id, []).append(document)

        registry_items: list[CitationRegistryItemSchema] = []
        for grouped_docs in grouped_documents.values():
            citation_id = cls.generate_temp_citation_id()
            payload = cls._build_temp_payload(grouped_docs)
            registry_items.extend(cls._flatten_temp_payload(citation_id, payload))
        return registry_items

    @classmethod
    def _group_registry_items(
        cls,
        items: list[CitationRegistryItemSchema],
    ) -> list[CitationRegistryItemSchema]:
        """Group item-level registry entries into persisted citation records."""
        grouped_items: OrderedDict[str, list[CitationRegistryItemSchema]] = OrderedDict()
        for item in items:
            grouped_items.setdefault(item.citationId, []).append(item)

        registry_items: list[CitationRegistryItemSchema] = []
        for grouped_flat_items in grouped_items.values():
            first_item = grouped_flat_items[0]
            if first_item.type == CitationType.RAG:
                registry_items.append(cls._group_rag_flat_items(grouped_flat_items))
            elif first_item.type == CitationType.ARTICLE:
                registry_items.append(cls._group_article_flat_items(grouped_flat_items))
            elif first_item.type == CitationType.TEMP:
                registry_items.append(cls._group_temp_flat_items(grouped_flat_items))
            else:
                registry_items.append(cls._group_web_flat_items(grouped_flat_items))
        return registry_items

    async def save_citations(
        self,
        message_id: int,
        items: list[CitationRegistryItemSchema],
        chat_id: str | None = None,
        flow_id: str | None = None,
    ) -> list[MessageCitation]:
        """Persist normalized citation items for a message."""
        if not items:
            return []

        grouped_items = self._group_registry_items(items)
        unique_items: OrderedDict[str, CitationRegistryItemSchema] = OrderedDict()
        for item in grouped_items:
            unique_items[item.citationId] = item

        citation_ids = list(unique_items)
        await self.repository.ensure_citations(
            [
                MessageCitation(
                    citation_id=item.citationId,
                    message_id=message_id,
                    chat_id=chat_id,
                    flow_id=flow_id,
                    citation_type=item.type.value,
                    access_scope=item.accessScope,
                    source_payload=self._dump_source_payload(item.sourcePayload),
                )
                for item in unique_items.values()
            ]
        )
        await self.repository.ensure_relations(
            [MessageCitationRelation(message_id=message_id, citation_id=citation_id) for citation_id in citation_ids]
        )
        return await self.repository.find_by_message_id(message_id)

    def save_citations_sync(
        self,
        message_id: int,
        items: list[CitationRegistryItemSchema],
        chat_id: str | None = None,
        flow_id: str | None = None,
    ) -> list[MessageCitation]:
        """Persist normalized citation items for a message synchronously."""
        if not items:
            return []

        find_by_message_id_sync = self.repository.find_by_message_id_sync
        ensure_citations_sync = self.repository.ensure_citations_sync
        ensure_relations_sync = self.repository.ensure_relations_sync

        grouped_items = self._group_registry_items(items)
        unique_items: OrderedDict[str, CitationRegistryItemSchema] = OrderedDict()
        for item in grouped_items:
            unique_items[item.citationId] = item

        citation_ids = list(unique_items)
        ensure_citations_sync(
            [
                MessageCitation(
                    citation_id=item.citationId,
                    message_id=message_id,
                    chat_id=chat_id,
                    flow_id=flow_id,
                    citation_type=item.type.value,
                    access_scope=item.accessScope,
                    source_payload=self.dump_source_payload(item.sourcePayload),
                )
                for item in unique_items.values()
            ]
        )
        ensure_relations_sync(
            [MessageCitationRelation(message_id=message_id, citation_id=citation_id) for citation_id in citation_ids]
        )
        return find_by_message_id_sync(message_id)

    def to_registry_item(self, citation: MessageCitation) -> CitationRegistryItemSchema:
        """Convert a persisted citation entity to schema."""
        source_payload = self._load_source_payload(citation.citation_type, citation.source_payload)
        return CitationRegistryItemSchema(
            citationId=citation.citation_id,
            type=CitationType(citation.citation_type),
            # Legacy rows persisted before F041 have no access_scope → default strict 'per_user'.
            accessScope=getattr(citation, "access_scope", None) or "per_user",
            sourcePayload=source_payload,
        )

    async def list_message_citations(self, message_id: int) -> list[CitationRegistryItemSchema]:
        """List all normalized citation items for a message."""
        citations = await self.repository.find_by_message_id(message_id)
        return [self.to_registry_item(citation) for citation in citations]

    async def list_message_citations_grouped(
        self, message_ids: list[int]
    ) -> dict[int, list[CitationRegistryItemSchema]]:
        grouped = {}
        # Bound IN parameters for DM8 even when a caller requests all history.
        for offset in range(0, len(message_ids), 200):
            rows = await self.repository.find_by_message_ids_grouped(message_ids[offset : offset + 200])
            grouped.update(
                {
                    message_id: [self.to_registry_item(row) for row in citations]
                    for message_id, citations in rows.items()
                }
            )
        return grouped

    async def get_citation(self, citation_id: str) -> CitationRegistryItemSchema | None:
        """Get one normalized citation item by business ID."""
        citation = await self.repository.find_by_citation_id(citation_id)
        if citation is None:
            return None
        return self.to_registry_item(citation)

    async def list_citations_by_ids(self, citation_ids: list[str]) -> list[CitationRegistryItemSchema]:
        """List normalized citation items by business IDs."""
        citations = await self.repository.find_by_citation_ids(citation_ids)
        citation_map = {citation.citation_id: self.to_registry_item(citation) for citation in citations}
        return [citation_map[citation_id] for citation_id in citation_ids if citation_id in citation_map]
