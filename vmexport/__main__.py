import argparse
import asyncio

from vmexport.exporter import VoiceMemoExporter


async def async_main():
    parser = argparse.ArgumentParser(description="Export audio files from macOS Voice Memo App.")
    parser.add_argument(
        "-s", "--source", type=str, help="Path to the Voice Memos source directory"
    )
    parser.add_argument("-o", "--output", type=str, help="Path to the export folder")
    parser.add_argument(
        "-f",
        "--format",
        type=str,
        default="{{ ZDATE.strftime('%Y%m%d%H%M%S') }}_"
        "{{ ZENCRYPTEDTITLE|replace(' ', '_') }}_{{ ZUNIQUEID }}",
        help="Jinja2 template for exported filenames. Available variables: "
        "ZENCRYPTEDTITLE, ZCUSTOMLABEL, ZDATE, ZDURATION, ZUNIQUEID. "
        "Date formatting: {{ZDATE.strftime('%%Y%%m%%d')}}",
    )

    args = parser.parse_args()

    exporter = VoiceMemoExporter(
        source_path=args.source,
        export_path=args.output,
        export_name_format=args.format,
    )
    await exporter.run()


def main():
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
