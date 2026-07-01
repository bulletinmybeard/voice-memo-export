import re
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from vmexport.exporter import DEFAULT_EXPORT_NAME_FORMAT, Memo, VoiceMemoExporter


def make_memo(**overrides: Any) -> Memo:
    data: dict[str, Any] = {
        "Z_PK": 1,
        "Z_ENT": 1,
        "Z_OPT": 1,
        "ZFLAGS": 0,
        "ZFOLDER": None,
        "ZDATE": 1672574400.0,
        "ZDURATION": 60.0,
        "ZEVICTIONDATE": None,
        "ZLOCALDURATION": 60.0,
        "ZCUSTOMLABEL": "Test Memo",
        "ZCUSTOMLABELFORSORTING": "Test Memo",
        "ZENCRYPTEDTITLE": "Test Memo",
        "ZPATH": "test.m4a",
        "ZUNIQUEID": "unique_id_1",
        "ZPLAYBACKPOSITION": 0.0,
        "ZSILENCEREMOVERENABLED": 0,
        "ZPLAYBACKRATE": 1.0,
        "source_path": "/source/test.m4a",
        "target_path": "/export/test.m4a",
        "status": "Exported!",
    }
    data.update(overrides)
    return Memo.model_validate(data)


def test_default_export_name_format_matches_cli():
    assert VoiceMemoExporter.default_export_name_format == DEFAULT_EXPORT_NAME_FORMAT


def test_voice_memo_exporter_initialization():
    with (
        patch("vmexport.exporter.platform.system", return_value="Darwin"),
        patch("vmexport.exporter.platform.mac_ver", return_value=("15.0.0", ("", "", ""), "")),
        patch("vmexport.exporter.VoiceMemoExporter._validate_paths"),
    ):
        exporter = VoiceMemoExporter()
        assert exporter.source_path is not None
        assert exporter.export_path is not None
        assert exporter.db_path.endswith("CloudRecordings.db")


def test_get_default_source_path_sonoma():
    with (
        patch("vmexport.exporter.platform.system", return_value="Darwin"),
        patch("vmexport.exporter.platform.mac_ver", return_value=("15.0.0", ("", "", ""), "")),
    ):
        path = VoiceMemoExporter._get_default_source_path()
        assert "Library" in path
        assert "group.com.apple.VoiceMemos.shared" in path


def test_get_default_source_path_pre_sonoma():
    with (
        patch("vmexport.exporter.platform.system", return_value="Darwin"),
        patch("vmexport.exporter.platform.mac_ver", return_value=("13.0.0", ("", "", ""), "")),
    ):
        path = VoiceMemoExporter._get_default_source_path()
        assert "Library" in path
        assert "com.apple.voicememos" in path


def test_get_default_source_path_non_macos():
    with (
        patch("vmexport.exporter.platform.system", return_value="Linux"),
        pytest.raises(OSError, match="macOS only"),
    ):
        VoiceMemoExporter._get_default_source_path()


def test_get_default_source_path_empty_mac_version():
    with (
        patch("vmexport.exporter.platform.system", return_value="Darwin"),
        patch("vmexport.exporter.platform.mac_ver", return_value=("", ("", "", ""), "")),
    ):
        path = VoiceMemoExporter._get_default_source_path()
        assert "com.apple.voicememos" in path


def test_sanitize_filename():
    assert VoiceMemoExporter._sanitize_filename("bad/name:test") == "bad_name_test"
    assert VoiceMemoExporter._sanitize_filename("  ..leading  ") == "leading"


def test_print_memo_row(capsys):
    memo = make_memo()

    with (
        patch("vmexport.exporter.platform.system", return_value="Darwin"),
        patch("vmexport.exporter.platform.mac_ver", return_value=("15.0.0", ("", "", ""), "")),
        patch("vmexport.exporter.VoiceMemoExporter._validate_paths"),
    ):
        exporter = VoiceMemoExporter()

    exporter.print_memo_row(memo)
    captured = capsys.readouterr()

    assert "[✓]" in captured.out
    assert "(00:01:00)" in captured.out
    assert "(Test Memo)" in captured.out
    assert "test.m4a" in captured.out
    assert "→" in captured.out

    date_pattern = r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}"
    assert re.search(date_pattern, captured.out) is not None


def test_print_memo_row_skipped(capsys):
    memo = make_memo(status="Skipped")

    with patch("vmexport.exporter.VoiceMemoExporter._validate_paths"):
        exporter = VoiceMemoExporter(source_path="/src", export_path="/out")

    exporter.print_memo_row(memo)
    captured = capsys.readouterr()
    assert "[○]" in captured.out


@pytest.mark.asyncio
async def test_export_memo_copies_file(tmp_path):
    source_dir = tmp_path / "source"
    export_dir = tmp_path / "export"
    source_dir.mkdir()
    export_dir.mkdir()

    source_file = source_dir / "memo.m4a"
    source_file.write_bytes(b"audio-data")

    memo = make_memo(
        source_path=str(source_file),
        ZENCRYPTEDTITLE="My Memo",
        ZUNIQUEID="abc123",
    )

    with patch("vmexport.exporter.VoiceMemoExporter._validate_paths"):
        exporter = VoiceMemoExporter(
            source_path=str(source_dir),
            export_path=str(export_dir),
            export_name_format="{{ZENCRYPTEDTITLE}}",
        )

    result = await exporter.export_memo(memo)

    assert result.status == "Exported!"
    assert result.target_path.endswith("My Memo.m4a")
    assert (export_dir / "My Memo.m4a").read_bytes() == b"audio-data"


@pytest.mark.asyncio
async def test_export_memo_skips_existing_file(tmp_path):
    source_dir = tmp_path / "source"
    export_dir = tmp_path / "export"
    source_dir.mkdir()
    export_dir.mkdir()

    source_file = source_dir / "memo.m4a"
    source_file.write_bytes(b"audio-data")
    existing = export_dir / "My Memo.m4a"
    existing.write_bytes(b"audio-data")

    memo = make_memo(source_path=str(source_file), ZENCRYPTEDTITLE="My Memo")

    with patch("vmexport.exporter.VoiceMemoExporter._validate_paths"):
        exporter = VoiceMemoExporter(
            source_path=str(source_dir),
            export_path=str(export_dir),
            export_name_format="{{ZENCRYPTEDTITLE}}",
        )

    result = await exporter.export_memo(memo)

    assert result.status == "Skipped"
    assert existing.read_bytes() == b"audio-data"


@pytest.mark.asyncio
async def test_export_memo_collision_uses_suffix(tmp_path):
    source_dir = tmp_path / "source"
    export_dir = tmp_path / "export"
    source_dir.mkdir()
    export_dir.mkdir()

    first_source = source_dir / "first.m4a"
    second_source = source_dir / "second.m4a"
    first_source.write_bytes(b"first")
    second_source.write_bytes(b"second")

    with patch("vmexport.exporter.VoiceMemoExporter._validate_paths"):
        exporter = VoiceMemoExporter(
            source_path=str(source_dir),
            export_path=str(export_dir),
            export_name_format="{{ZENCRYPTEDTITLE}}",
        )

    first = make_memo(source_path=str(first_source), ZENCRYPTEDTITLE="Same Name")
    second = make_memo(source_path=str(second_source), ZENCRYPTEDTITLE="Same Name")

    first_result = await exporter.export_memo(first)
    second_result = await exporter.export_memo(second)

    assert first_result.status == "Exported!"
    assert first_result.target_path.endswith("Same Name.m4a")
    assert second_result.status == "Exported!"
    assert second_result.target_path.endswith("Same Name_1.m4a")


@pytest.mark.asyncio
async def test_export_memo_missing_source(tmp_path):
    source_dir = tmp_path / "source"
    export_dir = tmp_path / "export"
    source_dir.mkdir()
    export_dir.mkdir()

    memo = make_memo(source_path=str(source_dir / "missing.m4a"))

    with patch("vmexport.exporter.VoiceMemoExporter._validate_paths"):
        exporter = VoiceMemoExporter(source_path=str(source_dir), export_path=str(export_dir))

    result = await exporter.export_memo(memo)

    assert result.status.startswith("Error:")
    assert "not found" in result.status


@pytest.mark.asyncio
async def test_run_prints_each_memo_once(tmp_path, capsys):
    source_dir = tmp_path / "source"
    export_dir = tmp_path / "export"
    source_dir.mkdir()
    export_dir.mkdir()

    memo = make_memo(source_path=str(source_dir / "memo.m4a"), status="Skipped")

    with (
        patch("vmexport.exporter.VoiceMemoExporter._validate_paths"),
        patch.object(
            VoiceMemoExporter,
            "export_all_memos",
            new=AsyncMock(return_value=[memo]),
        ),
    ):
        exporter = VoiceMemoExporter(source_path=str(source_dir), export_path=str(export_dir))
        await exporter.run()

    captured = capsys.readouterr()
    assert captured.out.count("[○]") == 1
    assert "Skipped:  1" in captured.out


@pytest.mark.asyncio
async def test_cli_interface():
    test_args = [
        "vmexport",
        "--source",
        "/test/source",
        "--output",
        "/test/export",
        "--format",
        '{{ZENCRYPTEDTITLE}}_{{ZDATE.strftime("%Y-%m-%d")}}',
    ]

    with (
        patch("sys.argv", test_args),
        patch("vmexport.exporter.VoiceMemoExporter._validate_paths"),
        patch("vmexport.__main__.VoiceMemoExporter", autospec=True) as mock_exporter,
    ):
        mock_exporter_instance = mock_exporter.return_value
        mock_exporter_instance.run = AsyncMock()

        from vmexport.__main__ import async_main

        await async_main()

        mock_exporter.assert_called_once_with(
            source_path="/test/source",
            export_path="/test/export",
            export_name_format='{{ZENCRYPTEDTITLE}}_{{ZDATE.strftime("%Y-%m-%d")}}',
        )
        mock_exporter_instance.run.assert_called_once()
