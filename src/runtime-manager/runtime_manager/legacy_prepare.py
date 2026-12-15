"""Explicit compatibility build; its input still comes from the scoped platform API."""

from runtime_manager.builder import BASE_IMAGES, _chunk_to_text, build_args_for, render_build_context
from runtime_manager.bundle_inputs import extract_archive
from runtime_manager.container_runner import ContainerRunner, ExecutionError, redact
from runtime_manager.source_facts import source_facts


def prepared_delivery(operation, image):
    body = operation["payload"]
    return {
        "mode": "source-image",
        "image_ref": image["Id"],
        "image_id": image["Id"],
        "platform": body["platform"],
        "runtime": body["runtime"],
        "profile": body.get("profile") or {},
        "startup": body.get("delivery", {}).get("startup", {}),
    }


def prepare_image(config, platform, docker, operation, *, checkpoint, report):
    if operation["payload"].get("legacy_build_state") == "started":
        raise ExecutionError("legacy_build_stop_unconfirmed")
    if operation["payload"].get("legacy_build_state") == "finished":
        tag = f"{config.image_prefix}:operation-{operation['operation_id']}"
        return prepared_delivery(operation, docker.inspect_image(tag))
    root = config.data_root / "tasks" / operation["operation_id"]
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "source.tar.gz"
    platform.download(
        operation["operation_id"],
        operation["payload"]["source_artifact_id"],
        archive,
        max_bytes=operation["payload"].get("source_limits", {}).get("compressed", 50 * 1024 * 1024),
    )
    source = root / "legacy-source"
    if not source.exists():
        limits = operation["payload"].get("source_limits", {})
        extract_archive(
            archive,
            source,
            max_bytes=limits.get("unpacked", 200 * 1024 * 1024),
            max_entries=limits.get("entries", 20000),
        )
    if not (source / "bisheng-app.yaml").exists():
        children = list(source.iterdir())
        if len(children) == 1 and children[0].is_dir():
            source = children[0]
    body = operation["payload"]
    runtime = body["runtime"]
    profile = body.get("profile") or {}
    # Only pre-upgrade in-flight operations lack a platform-resolved profile.
    reference = profile.get("runtime_image") or BASE_IMAGES[runtime]
    if profile:
        image_id = ContainerRunner(config, docker, checkpoint=checkpoint).ensure_image(
            reference,
            platform=body["platform"],
            expected_id=profile["runtime_image_id"],
            role="runtime",
        )
        base = docker.inspect_image(image_id)
    else:
        try:
            base = docker.inspect_image(reference)
        except Exception as exc:
            if not isinstance(exc, KeyError) and getattr(exc, "status_code", None) != 404:
                raise
            if body.get("offline") or config.image_pull_policy == "never":
                raise ExecutionError("legacy_base_image_missing", image_role="base", image_ref=reference) from exc
            if config.image_pull_policy != "if-not-present":
                raise ExecutionError("image_pull_policy_invalid") from exc
            checkpoint()
            docker.pull_image(reference)
            base = docker.inspect_image(reference)
    if base.get("Os", "linux") + "/" + base.get("Architecture", "") != body["platform"]:
        raise ExecutionError("legacy_base_platform_mismatch", image_role="base", image_ref=reference)
    if profile.get("runtime_image_id") and base.get("Id") != profile["runtime_image_id"]:
        raise ExecutionError("runtime_image_identity_mismatch")
    if not base.get("Id", "").startswith("sha256:"):
        raise ExecutionError("image_identity_unavailable")
    for name, content in render_build_context(
        runtime,
        {
            "port": body.get("port", 8080),
            "base_image": base["Id"],
            "prebuilt_runtime": bool(profile),
            "app_uid": profile.get("uid", 10001),
            "app_gid": profile.get("gid", 10001),
            **source_facts(runtime, source),
        },
    ).items():
        (source / name).write_text(content)
    checkpoint()
    tag = f"{config.image_prefix}:operation-{operation['operation_id']}"
    args = build_args_for(config, runtime)
    if not body.get("offline") and config.egress_enabled:
        from runtime_manager.egress import build_package_sources, egress_env

        credentials = platform.egress(
            operation["operation_id"],
            "build",
            package_sources=build_package_sources(config),
        )
        proxy = egress_env(config, **credentials)
        args.update({key: value for key, value in proxy.items() if key in {"HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"}})
    report("preparing", detail={"legacy_build_state": "started"})
    failed = False
    tail = []
    # No caller Dockerfile, arbitrary build args or production volume enters this path.
    for chunk in docker.build_image(
        context_dir=str(source),
        dockerfile="Dockerfile",
        tag=tag,
        buildargs=args,
        memory_bytes=int(body.get("tier", {}).get("memory_mb", 1024)) * 1024 * 1024,
        network_mode="none" if body.get("offline") else config.build_network,
    ):
        checkpoint()
        error, message = _chunk_to_text(chunk)
        tail.append(redact(str(error or message or ""), args)[-2048:])
        tail = tail[-40:]
        failed = failed or bool(error)
    report("preparing", detail={"legacy_build_state": "finished"})
    if failed:
        raise ExecutionError("legacy_build_failed", "\n".join(tail)[-16384:])
    image = docker.inspect_image(tag)
    return prepared_delivery(operation, image)
