import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import ClientConnectionError

from bisheng.common.errcode.finetune import FinetuneInferenceValidationError, FinetunePreflightError
from bisheng.finetune.domain.models.finetune import Finetune, FinetuneDao
from bisheng.finetune.domain.models.model_deploy import ModelDeployDao
from bisheng.finetune.domain.services.finetune import FinetuneService
from bisheng.finetune.domain.services.ft_errors import ft_failure_reason
from bisheng.finetune.domain.sft_backend import SFTBackend
from bisheng.finetune.schemas import FinetuneInferenceReq


def task(**overrides):
    return Finetune(
        **{
            "id": "job",
            "model_name": "trained-model",
            "base_model_name": "base",
            "server": 7,
            "base_model": 8,
            "user_id": 1,
            "user_name": "owner",
            "status": 4,
            "stage": "completed",
            "sft_endpoint": "http://ft",
            "extra_params": {"contract_version": 2, "capability_id": "text"},
            "data_type": "text",
            "artifact_report": {"complete": True},
            "train_data": [{"name": "train.json", "url": "stored"}],
            "dataset_report": {"files": [{"data_type": "text"}]},
            **overrides,
        }
    )


@pytest.mark.parametrize(
    "reply",
    [
        (True, {"completed": False, "answer": "partial", "reason": "Runner did not complete"}),
        (True, {"completed": True, "answer": "  "}),
        (True, {"completed": True, "answer": {"text": "invalid answer type"}}),
        (True, {"answer": "unconfirmed"}),
        (True, {"completed": 1, "answer": "unconfirmed"}),
        (False, '{"data":{"error":"GPU busy"},"input":{"password":"hidden-input"}}'),
    ],
)
async def test_failed_or_incomplete_inference_records_failure_without_changing_training(monkeypatch, reply):
    current = task(inference_validation={"baseline": {"completed": True, "answer": "previous baseline"}})
    monkeypatch.setattr(FinetuneService, "_get_job", AsyncMock(return_value=current))
    save = AsyncMock()
    monkeypatch.setattr(FinetuneDao, "update_job", save)
    monkeypatch.setattr(SFTBackend, "validate_inference", AsyncMock(return_value=reply))

    with pytest.raises(FinetuneInferenceValidationError) as error:
        await FinetuneService.validate_inference("job", FinetuneInferenceReq(prompt="new question"))

    failure = current.inference_validation["adapter"]
    assert failure["completed"] is False
    assert failure["reason"] == error.value.kwargs["reason"]
    assert current.inference_validation["last_result"] == failure
    assert current.inference_validation["baseline"]["answer"] == "previous baseline"
    assert current.status == 4 and current.stage == "completed"
    assert "partial" not in json.dumps(failure) and "hidden-input" not in json.dumps(failure)
    save.assert_awaited_once_with(current)


async def test_inference_connection_failure_is_recorded_and_sanitized(monkeypatch):
    current = task()
    monkeypatch.setattr(FinetuneService, "_get_job", AsyncMock(return_value=current))
    monkeypatch.setattr(FinetuneDao, "update_job", AsyncMock())
    monkeypatch.setattr(
        SFTBackend,
        "validate_inference",
        AsyncMock(side_effect=ClientConnectionError("Cannot reach http://private.example:8000?token=private-token")),
    )
    with pytest.raises(FinetuneInferenceValidationError) as error:
        await FinetuneService.validate_inference("job", FinetuneInferenceReq(prompt="question", baseline=True))
    assert "Cannot reach" in error.value.kwargs["reason"]
    assert "private" not in error.value.kwargs["reason"]
    assert current.inference_validation["baseline"]["completed"] is False
    assert current.status == 4 and current.stage == "completed"


async def test_completed_inference_accepts_nonempty_response_without_changing_training(monkeypatch):
    current = task(stage="checking_artifacts")
    monkeypatch.setattr(FinetuneService, "_get_job", AsyncMock(return_value=current))
    monkeypatch.setattr(FinetuneDao, "update_job", AsyncMock())
    reply = {"completed": True, "answer": " ", "response": "real output"}
    monkeypatch.setattr(SFTBackend, "validate_inference", AsyncMock(return_value=(True, reply)))
    assert await FinetuneService.validate_inference("job", FinetuneInferenceReq(prompt="question")) == reply
    assert current.stage == "checking_artifacts" and current.status == 4


def test_failure_summary_keeps_reason_and_masks_connector_credentials():
    reason = ft_failure_reason(
        {
            "detail": {
                "reason": "GPU busy; password='source-password' secret_key='source-secret' "
                "access_key='source-access' session_token='source-session' at https://private.example/ft",
                "input": "do not echo request body",
            }
        },
        "failed",
    )
    assert "GPU busy" in reason
    assert all(secret not in reason for secret in ("source-", "private.example", "request body"))


async def test_create_recheck_returns_failed_check_and_does_not_submit(monkeypatch):
    current = task(status=1)
    monkeypatch.setattr(FinetuneService, "validate_uploaded_datasets", AsyncMock())
    monkeypatch.setattr(
        FinetuneService,
        "get_sft_server",
        AsyncMock(return_value=SimpleNamespace(id=7, server="FT", endpoint="", sft_endpoint="http://ft")),
    )
    monkeypatch.setattr(FinetuneService, "verify_job_model_name", AsyncMock())
    monkeypatch.setattr(ModelDeployDao, "find_model", AsyncMock(return_value=SimpleNamespace(model="base", server="7")))
    monkeypatch.setattr(FinetuneDao, "find_job_by_model_name", AsyncMock(return_value=None))
    monkeypatch.setattr(
        FinetuneService,
        "preflight",
        AsyncMock(return_value={"passed": False, "checks": [{"name": "gpu", "passed": False, "detail": "GPU busy"}]}),
    )
    submit = AsyncMock()
    monkeypatch.setattr(SFTBackend, "create_job", submit)
    with pytest.raises(FinetunePreflightError) as error:
        await FinetuneService.create_job(current, SimpleNamespace(user_id=1))
    assert error.value.kwargs["reason"] == "gpu: GPU busy"
    assert error.value.kwargs["checks"] == [{"name": "gpu", "passed": False, "reason": "GPU busy"}]
    submit.assert_not_awaited()


@pytest.mark.parametrize("failed_request", ["get_job_log", "get_job_metrics"])
@pytest.mark.parametrize("remote_status", ["RUNNING", "FINISHED", "CANCELLED"])
async def test_detail_returns_last_data_and_observed_state_when_auxiliary_request_times_out(
    monkeypatch, failed_request, remote_status
):
    current = task(status=1, stage="training", log_path="stored-log", report={"loss": 0.4})
    monkeypatch.setattr(FinetuneService, "_get_job", AsyncMock(return_value=current))
    monkeypatch.setattr(FinetuneDao, "update_job", AsyncMock())
    monkeypatch.setattr(
        SFTBackend,
        "get_job_status",
        AsyncMock(return_value=(True, {"status": remote_status, "config": {"max_steps": 12}})),
    )
    monkeypatch.setattr(SFTBackend, "get_job_log", AsyncMock(return_value=(True, {"log_data": "new log"})))
    monkeypatch.setattr(SFTBackend, "get_job_metrics", AsyncMock(return_value=(True, {"report": {"loss": 0.3}})))
    monkeypatch.setattr(SFTBackend, failed_request, AsyncMock(side_effect=TimeoutError("request timeout")))
    monkeypatch.setattr(FinetuneService, "upload_job_log", AsyncMock(return_value="new-log"))
    monkeypatch.setattr(FinetuneService, "get_job_log", AsyncMock(return_value='{"step":1,"loss":0.4}'))

    result = await FinetuneService.get_job_info("job")
    assert result["refresh_failed"] is True
    assert result["finetune"]["status"] == {"RUNNING": 1, "FINISHED": 4, "CANCELLED": 3}[remote_status]
    assert result["config_snapshot"] == {"max_steps": 12}
    if failed_request == "get_job_log":
        assert current.log_path == "stored-log"
    else:
        assert result["report"]["loss"] == 0.4
    assert result["log"] == '{"step":1,"loss":0.4}'
    assert current.report["_refresh_pending"] is True

    monkeypatch.setattr(SFTBackend, "get_job_log", AsyncMock(return_value=(True, {"log_data": "final log"})))
    monkeypatch.setattr(SFTBackend, "get_job_metrics", AsyncMock(return_value=(True, {"report": {"loss": 0.2}})))
    # Reload the saved row to exercise the retry marker across requests/processes.
    current = Finetune.model_validate(current.model_dump())
    monkeypatch.setattr(FinetuneService, "_get_job", AsyncMock(return_value=current))
    recovered = await FinetuneService.get_job_info("job")
    assert recovered["refresh_failed"] is False
    assert recovered["report"]["loss"] == 0.2
    assert "_refresh_pending" not in recovered["report"]
    assert current.log_path == "new-log"
    assert SFTBackend.get_job_status.await_count == 2


async def test_confirmed_cancel_preserves_last_log_through_failed_refresh_until_recovery(monkeypatch):
    current = task(status=1, stage="training", log_path="stored-log")
    monkeypatch.setattr(FinetuneService, "_get_job", AsyncMock(return_value=current))
    monkeypatch.setattr(FinetuneDao, "change_status", AsyncMock(return_value=True))
    monkeypatch.setattr(FinetuneDao, "update_job", AsyncMock())
    monkeypatch.setattr(SFTBackend, "cancel_job", AsyncMock(return_value=(True, {"status": "CANCELLED"})))
    monkeypatch.setattr(SFTBackend, "get_job_status", AsyncMock(return_value=(True, {"status": "CANCELLED"})))
    monkeypatch.setattr(
        SFTBackend,
        "get_job_log",
        AsyncMock(side_effect=[TimeoutError("request timeout"), (True, {"log_data": "final cancellation log"})]),
    )
    monkeypatch.setattr(SFTBackend, "get_job_metrics", AsyncMock(return_value=(True, {"report": {}})))
    monkeypatch.setattr(FinetuneService, "upload_job_log", AsyncMock(return_value="final-log"))
    monkeypatch.setattr(FinetuneService, "get_job_log", AsyncMock(return_value="last known log"))

    cancelled = await FinetuneService.cancel_job("job", SimpleNamespace(user_name="owner"))
    assert cancelled.status == 3 and cancelled.stage == "cancelled"
    assert cancelled.log_path == "stored-log" and cancelled.report["_refresh_pending"] is True

    disconnected = await FinetuneService.get_job_info("job")
    assert disconnected["refresh_failed"] is True
    assert disconnected["finetune"]["status"] == 3 and disconnected["log"] == "last known log"
    assert current.log_path == "stored-log"

    recovered = await FinetuneService.get_job_info("job")
    assert recovered["refresh_failed"] is False and recovered["finetune"]["status"] == 3
    assert current.log_path == "final-log" and not (current.report or {}).get("_refresh_pending")
    assert SFTBackend.get_job_log.await_count == 2
    assert SFTBackend.get_job_status.await_count == 3
