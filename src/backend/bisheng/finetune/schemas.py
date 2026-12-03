from typing import Any, Literal

from pydantic import BaseModel, Field, SecretStr, field_validator

from bisheng.finetune.domain.models.finetune import FinetuneBase, TrainMethod

INLINE_MANIFEST_MAX_BYTES = 20 * 1024 * 1024
# A JSON encoder may escape one UTF-8 byte as six ASCII bytes (for example, DEL).
DATASET_IMPORT_MAX_BYTES = 6 * INLINE_MANIFEST_MAX_BYTES + 2 * 1024 * 1024


class FinetuneResponse(FinetuneBase):
    """Task data for browser consumers; service addresses remain server-side."""

    rt_endpoint: str = Field(default="", exclude=True)
    sft_endpoint: str = Field(default="", exclude=True)
    contract_version: int = 1

    @classmethod
    def from_job(cls, job: FinetuneBase | dict) -> "FinetuneResponse":
        data = job.model_dump() if isinstance(job, FinetuneBase) else dict(job)
        data.setdefault("contract_version", data["extra_params"].get("contract_version", 1))
        return cls.model_validate(data)


class DatasetCredentials(BaseModel):
    """Secrets for a remote dataset source, typed again for each job and only forwarded to the training service."""

    model_config = {"extra": "forbid", "hide_input_in_errors": True}
    password: SecretStr | None = None
    access_key: SecretStr | None = None
    secret_key: SecretStr | None = None
    session_token: SecretStr | None = None


class FinetuneCreateReq(BaseModel):
    model_config = {"hide_input_in_errors": True}
    server: int = Field(description="RelatedRTSERVICESID")
    base_model: int = Field(description="Foundation ModelID")
    model_name: str = Field(max_length=50, description="Model Name")
    method: TrainMethod = Field(description="Training Methods")
    extra_params: dict = Field(default_factory=dict, description="Additional parameters required for training tasks")
    train_data: list[dict] | None = Field(default=None, description="Personal training data")
    preset_data: list[dict] | None = Field(default=None, description="Preset training data")
    contract_version: int = Field(default=1, ge=1, le=2)
    data_type: Literal["text", "image_text", "video_text"] | None = None
    capability_id: str | None = None
    dataset_report: dict[str, Any] | None = None
    dataset_credentials: DatasetCredentials | None = Field(default=None, exclude=True, repr=False)


class FinetunePreflightReq(BaseModel):
    server: int
    base_model: int
    capability_id: str
    data_type: Literal["text", "image_text", "video_text"]
    method: TrainMethod
    parameters: dict[str, Any] = Field(default_factory=dict)


class FinetuneInferenceReq(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    media_url: str | None = None
    generation: dict[str, Any] = Field(default_factory=dict)

    baseline: bool = False


class DatasetConnection(BaseModel):
    model_config = {"extra": "forbid", "hide_input_in_errors": True}
    endpoint: str = Field(min_length=1, max_length=512)
    username: str | None = Field(default=None, max_length=256)
    password: SecretStr | None = Field(default=None, exclude=True)
    access_key: SecretStr | None = Field(default=None, exclude=True)
    secret_key: SecretStr | None = Field(default=None, exclude=True)
    session_token: SecretStr | None = Field(default=None, exclude=True)
    bucket: str | None = Field(default=None, max_length=255)
    region: str | None = Field(default=None, max_length=128)
    tls: bool = False
    host_fingerprint: str | None = Field(default=None, max_length=128)


class DatasetImportReq(BaseModel):
    model_config = {"extra": "forbid", "hide_input_in_errors": True}
    name: str = Field(min_length=1, max_length=100)
    data_type: Literal["text", "image_text", "video_text"]
    source: Literal["ftp", "sftp", "s3"]
    connection: DatasetConnection = Field(repr=False, exclude=True)
    manifest_path: str | None = Field(default=None, max_length=2048)
    manifest_text: str | None = Field(default=None, max_length=INLINE_MANIFEST_MAX_BYTES, repr=False, exclude=True)
    manifest_filename: str = Field(default="train.json", max_length=100)
    media_root: str = Field(default="", max_length=2048)

    @field_validator("manifest_text")
    @classmethod
    def check_manifest_bytes(cls, value: str | None) -> str | None:
        if value is not None and len(value.encode("utf-8")) > INLINE_MANIFEST_MAX_BYTES:
            raise ValueError("Inline manifest exceeds 20 MiB")
        return value
