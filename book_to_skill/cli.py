import sys

# Keep a deployed skill directory clean: importing the package below would
# otherwise write __pycache__/*.pyc beside the sources, leaving build artifacts
# inside the skill. `__name__` is bound before the module body runs, so this
# holds for a direct invocation and never mutates an embedding process that
# merely imports this module. Must be set BEFORE `book_to_skill` is imported.
if __name__ == "__main__":
    sys.dont_write_bytecode = True
from book_to_skill.utils import main as utils_main
from book_to_skill.pdf_inspector_integration import (
    enrich_pdf_inspector_metadata,
    install_pdf_inspector_hook,
)


def main():
    # Force UTF-8 stdout/stderr to avoid UnicodeEncodeError on Windows console
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            # Ignore if the stream does not support reconfigure (e.g. mock streams during testing)
            pass

    # `pack-openbot <skill_dir>` builds the shipping pack of a generated skill.
    # It runs before the extractor path so it never touches the work directory.
    if len(sys.argv) >= 3 and sys.argv[1] == "pack-openbot":
        import json
        from pathlib import Path

        from book_to_skill.openbot import build_openbot_pack

        result = build_openbot_pack(Path(sys.argv[2]))
        print(json.dumps(result, indent=2))
        return

    # pdf-inspector is an optional accelerator/trust layer. When unavailable,
    # this hook is a no-op and the legacy extraction chain behaves unchanged.
    install_pdf_inspector_hook()
    utils_main()
    enrich_pdf_inspector_metadata()


# Expose main for packaging console scripts entry points
if __name__ == "__main__":
    main()
