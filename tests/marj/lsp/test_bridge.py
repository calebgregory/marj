import asyncio
import tempfile

from pygls import uris, workspace

from marj.lsp import bridge, documents, registry


def test_a_focus_report_from_before_the_bridge_starts_goes_into_its_record(
    monkeypatch, tmp_path
) -> None:
    with tempfile.TemporaryDirectory(prefix="lma-br-", dir="/tmp") as state:  # a short socket path
        monkeypatch.setenv("MARJ_STATE_DIR", state)
        ls = documents.CommentsServer()
        ls.protocol._workspace = workspace.Workspace(uris.from_fs_path(str(tmp_path)))
        bridge.note_focus(ls, True)  # as a client's on_init can, before `initialized` is done

        asyncio.run(bridge.start(ls))
        [record] = registry.live()
        bridge.stop(ls)

    assert record.in_focus and record.focused is not None
