from core.plugins.plugin_worker import PluginWorker


def test_plugin_worker_task_context_reports_progress_and_partial_results():
    progress = []
    partial = []
    finished = []

    def task(task_context=None):
        task_context.report(1, 2, "Searching")
        task_context.publish({"record_id": "one"})
        return "done"

    worker = PluginWorker(task, pass_task_context=True)
    worker.progress.connect(lambda current, total, message: progress.append((current, total, message)))
    worker.partial.connect(partial.append)
    worker.finished.connect(finished.append)
    worker.run()

    assert progress == [(1, 2, "Searching")]
    assert partial == [{"record_id": "one"}]
    assert finished == ["done"]
