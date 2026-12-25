"""Offload server-side SPACE copies without racing cancellation against cleanup."""

import asyncio


async def upload_io(is_copy, operation, /, *args, **kwargs):
    if not is_copy:
        return operation(*args, **kwargs)
    # A cancelled asyncio waiter does not stop an in-flight PUT or file write.
    # Compensation and temporary-directory removal must wait for it to settle.
    task = asyncio.create_task(asyncio.to_thread(operation, *args, **kwargs))
    interrupted = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            interrupted = exc
    result = task.result()
    if interrupted is not None:
        raise interrupted
    return result
