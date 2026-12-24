from bisheng.llm.domain.repositories.privacy_audit import purge_privacy_audit
from bisheng.worker.main import bisheng_celery


@bisheng_celery.task(name="bisheng.worker.privacy.purge")
def purge():
    purge_privacy_audit()
