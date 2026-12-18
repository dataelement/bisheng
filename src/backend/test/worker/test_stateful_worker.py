from bisheng.worker.utils.stateful_worker import StatefulWorker


def test_find_task_node_sync_refreshes_alive_nodes(monkeypatch):
    worker = StatefulWorker()
    saved = {}

    def refresh_alive_nodes():
        worker.consistent_hash.add_node("workflow_celery@worker-1")

    monkeypatch.setattr(worker, "update_alive_nodes_sync", refresh_alive_nodes)
    monkeypatch.setattr(worker, "_find_bound_node_sync", lambda hash_key: None)
    monkeypatch.setattr(
        worker,
        "_save_bound_node_sync",
        lambda hash_key, node: saved.update({hash_key: node}),
    )

    assigned = worker.find_task_node_sync("evaluation-hash-key")

    assert assigned == "workflow_celery@worker-1"
    assert saved == {"evaluation-hash-key": "workflow_celery@worker-1"}
