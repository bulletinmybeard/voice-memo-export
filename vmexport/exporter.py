import asyncio
from datetime import datetime, timedelta
import logging
import os
import platform
import re
import shutil
import time

import aiosqlite
from colorama import Fore, Style
from jinja2 import Environment
from pydantic import BaseModel, Field
from slugify import slugify

DEFAULT_EXPORT_NAME_FORMAT = (
    "{{ZDATE.strftime('%Y%m%d%H%M%S')}}_{{ZENCRYPTEDTITLE|replace(' ', '_')}}_{{ZUNIQUEID}}"
)

MEMO_COLUMNS = (
    "Z_PK",
    "Z_ENT",
    "Z_OPT",
    "ZFLAGS",
    "ZFOLDER",
    "ZDATE",
    "ZDURATION",
    "ZEVICTIONDATE",
    "ZLOCALDURATION",
    "ZCUSTOMLABEL",
    "ZCUSTOMLABELFORSORTING",
    "ZENCRYPTEDTITLE",
    "ZPATH",
    "ZUNIQUEID",
    "ZPLAYBACKPOSITION",
    "ZSILENCEREMOVERENABLED",
    "ZPLAYBACKRATE",
)

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


class Memo(BaseModel):
    Z_PK: int
    Z_ENT: int
    Z_OPT: int
    ZFLAGS: int
    ZFOLDER: int | str | None
    ZDATE: float
    ZDURATION: float
    ZEVICTIONDATE: float | None
    ZLOCALDURATION: float
    ZCUSTOMLABEL: str
    ZCUSTOMLABELFORSORTING: str
    ZENCRYPTEDTITLE: str
    ZPATH: str
    ZUNIQUEID: str
    ZPLAYBACKPOSITION: float
    ZSILENCEREMOVERENABLED: int
    ZPLAYBACKRATE: float
    source_path: str
    target_path: str = ""
    status: str = "Pending"
    date: datetime = Field(default_factory=lambda: datetime.now())

    def get_formatted_date(self) -> datetime:
        return datetime.fromtimestamp(self.ZDATE + 978307200.825232)


class VoiceMemoExporter:
    default_export_name_format: str = DEFAULT_EXPORT_NAME_FORMAT

    def __init__(
        self,
        source_path: str | None = None,
        export_path: str | None = None,
        export_name_format: str = default_export_name_format,
    ):
        self.export_name_format = export_name_format
        self.source_path = source_path or self._get_default_source_path()
        self.export_path = export_path or os.path.expanduser("~/Voice Memos Export")
        self.db_path = os.path.join(self.source_path, "CloudRecordings.db")

        self._jinja_env = Environment(autoescape=False)  # noqa: S701 — filenames, not HTML
        self._jinja_env.filters["slugify"] = slugify
        self._filename_template = self._jinja_env.from_string(self.export_name_format)

        self._validate_paths()

    @staticmethod
    def _get_default_source_path() -> str:
        """Get the default source path for macOS Voice Memos."""
        home = os.path.expanduser("~")
        if platform.system() != "Darwin":
            raise OSError("This script is designed to run on macOS only.")

        mac_version = platform.mac_ver()[0]
        major_version = int(mac_version.split(".")[0]) if mac_version else 0
        if major_version >= 14:
            return os.path.join(
                home,
                "Library",
                "Group Containers",
                "group.com.apple.VoiceMemos.shared",
                "Recordings",
            )
        return os.path.join(
            home,
            "Library",
            "Application Support",
            "com.apple.voicememos",
            "Recordings",
        )

    def _validate_paths(self) -> None:
        logger.debug("Source Path: %r", self.source_path)
        logger.debug("Export Path: %r", self.export_path)
        logger.debug("SQLite db file path: %r", self.db_path)
        if not os.path.exists(self.source_path):
            raise FileNotFoundError(f"Source path does not exist: {self.source_path}")
        if not os.path.exists(self.db_path):
            raise FileNotFoundError(f"Database file not found: {self.db_path}")
        if not os.path.exists(self.export_path):
            try:
                os.makedirs(self.export_path, exist_ok=True)
                logger.info("Created export path: %r", self.export_path)
            except OSError as exc:
                raise FileNotFoundError(
                    f"Export path does not exist and could not be created: {self.export_path}"
                ) from exc

    async def query_all_memos(self) -> list[Memo]:
        """Query all memos from the database and convert them into Memo objects."""
        column_list = ", ".join(MEMO_COLUMNS)
        query = f"SELECT {column_list} FROM ZCLOUDRECORDING WHERE ZPATH IS NOT NULL ORDER BY ZDATE"  # noqa: S608

        async with (
            aiosqlite.connect(self.db_path) as conn,
            conn.execute(query) as cursor,
        ):
            rows = await cursor.fetchall()

        return [
            Memo(
                **dict(zip(MEMO_COLUMNS, row, strict=True)),
                source_path=os.path.join(self.source_path, row[MEMO_COLUMNS.index("ZPATH")]),
                target_path="",
                date=datetime.fromtimestamp(row[MEMO_COLUMNS.index("ZDATE")] + 978307200.825232),
            )
            for row in rows
        ]

    @staticmethod
    def _sanitize_filename(name: str) -> str:
        name = re.sub(r'[/\\:*?"<>|]', "_", name)
        name = name.strip(". ")
        return name

    @staticmethod
    def _files_identical(path_a: str, path_b: str) -> bool:
        """Best-effort check whether an export already exists for this source file."""
        try:
            return os.path.getsize(path_a) == os.path.getsize(path_b)
        except OSError:
            return False

    def _resolve_target_path(self, new_filename: str, source_path: str) -> tuple[str, str | None]:
        """Return target path and 'Skipped' when an identical export already exists."""
        base_target = os.path.join(self.export_path, f"{new_filename}.m4a")
        if os.path.exists(base_target) and self._files_identical(source_path, base_target):
            return base_target, "Skipped"

        target_path = base_target
        counter = 1
        while os.path.exists(target_path):
            suffixed = os.path.join(self.export_path, f"{new_filename}_{counter}.m4a")
            if self._files_identical(source_path, suffixed):
                return suffixed, "Skipped"
            target_path = suffixed
            counter += 1

        return target_path, None

    async def export_memo(self, memo: Memo) -> Memo:
        """Export a memo to the export path."""
        if not os.path.exists(memo.source_path):
            memo.status = f"Error: Source file not found: {os.path.basename(memo.source_path)}"
            return memo

        context = memo.model_dump()
        context["ZDATE"] = memo.get_formatted_date()

        new_filename = self._filename_template.render(context)
        new_filename = self._sanitize_filename(new_filename)
        if not new_filename:
            memo.status = "Error: Filename template produced an empty name"
            return memo

        memo.target_path, skip_status = self._resolve_target_path(new_filename, memo.source_path)
        if skip_status == "Skipped":
            memo.status = "Skipped"
            return memo

        if not os.access(os.path.dirname(memo.target_path), os.W_OK):
            memo.status = (
                f"Error: Permission denied for target directory: "
                f"{os.path.dirname(memo.target_path)}"
            )
            return memo

        try:
            shutil.copyfile(memo.source_path, memo.target_path)
            mod_time = time.mktime(memo.get_formatted_date().timetuple())
            os.utime(memo.target_path, (mod_time, mod_time))
            memo.status = "Exported!"
        except FileNotFoundError:
            memo.status = f"Error: Source file not found: {os.path.basename(memo.source_path)}"
        except PermissionError:
            memo.status = f"Error: Permission denied for file: {os.path.basename(memo.source_path)}"
        except OSError as e:
            memo.status = f"Error: I/O error occurred: {e!s}"
        except Exception as e:
            memo.status = f"Error: Unexpected error: {e!s}"

        return memo

    async def export_all_memos(self) -> list[Memo]:
        """Process and export all memos in the database."""
        memos = await self.query_all_memos()
        tasks = [self.export_memo(memo) for memo in memos]
        return await asyncio.gather(*tasks)

    @staticmethod
    def format_duration(duration: float) -> str:
        """Format the duration in seconds into a human-readable string."""
        return str(timedelta(seconds=duration)).split(".")[0].zfill(8)

    @staticmethod
    def truncate_path(path: str, length: int = 20) -> str:
        """Truncate a file path to a specified length."""
        if len(path) <= length:
            return path
        return "..." + path[-(length - 3) :]

    def print_memo_row(self, memo: Memo) -> None:
        """Print a formatted row for a memo in the export."""
        date_str = memo.date.strftime("%Y-%m-%d %H:%M:%S")
        duration_str = self.format_duration(memo.ZDURATION)
        source_file = os.path.basename(memo.source_path)
        target_file = os.path.basename(memo.target_path) if memo.target_path else "N/A"

        source_truncated = self.truncate_path(source_file)
        target_truncated = self.truncate_path(target_file)

        if memo.status == "Exported!":
            status_symbol = "✓"
            status_color = Fore.GREEN
        elif memo.status == "Skipped":
            status_symbol = "○"
            status_color = Fore.YELLOW
        elif memo.status.startswith("Warning:"):
            status_symbol = "!"
            status_color = Fore.YELLOW
        elif memo.status == "Pending":
            status_symbol = "•"
            status_color = Fore.BLUE
        else:
            status_symbol = "!"
            status_color = Fore.RED

        arrow_symbol = f"{Fore.GREEN}→{Style.RESET_ALL}"
        title_part = f" ({memo.ZENCRYPTEDTITLE})" if memo.ZENCRYPTEDTITLE else ""

        main_line = (
            f"{status_color}[{status_symbol}]{Style.RESET_ALL} "
            f"{date_str} ({duration_str}){title_part} "
            f"{source_truncated} {arrow_symbol} {target_truncated}"
        )
        print(main_line)

        if memo.status not in ["Exported!", "Pending", "Skipped"]:
            error_message = memo.status.replace("Error: ", "").replace("Warning: ", "")
            print(f"{status_color} └─ {error_message}{Style.RESET_ALL}")

    async def run(self) -> None:
        """Run the voice memo exporter."""
        print(f"Exporting voice memos to: {self.export_path}\n")

        exported_memos = await self.export_all_memos()

        for memo in exported_memos:
            self.print_memo_row(memo)

        exported_count = sum(1 for memo in exported_memos if memo.status == "Exported!")
        skipped_count = sum(1 for memo in exported_memos if memo.status == "Skipped")
        error_count = len(exported_memos) - exported_count - skipped_count

        print(f"\nExport complete. {len(exported_memos)} memos processed.")
        print(f"  Exported: {exported_count}")
        print(f"  Skipped:  {skipped_count}")
        if error_count:
            print(f"  Errors:   {error_count}")
        print(f"Exported to: {self.export_path}")
