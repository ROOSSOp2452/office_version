"""Derive forwarders from Qt's actual PE imports and verify the ICU exports."""
from pathlib import Path
import re


def required_symbols(qt):
    symbols = set()
    for entry in qt.DIRECTORY_ENTRY_IMPORT:
        if entry.dll.lower() == b"icuuc.dll":
            for symbol in entry.imports:
                if symbol.name is None:
                    raise ValueError("Ordinal ICU imports are unsupported")
                name = symbol.name.decode("ascii")
                if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", name):
                    raise ValueError("Unsafe ICU symbol: " + name)
                symbols.add(name)
    if len(symbols) != 20:
        raise ValueError(f"Qt ICU import contract changed: expected 20, found {len(symbols)}")
    return symbols


def forwarding_definition(required, available):
    missing = required - available
    if missing:
        raise ValueError("Missing ICU exports: " + ", ".join(sorted(missing)))
    return "LIBRARY icuuc\nEXPORTS\n" + "".join(f"  {name}=icuuc74.{name}\n" for name in sorted(required))


if __name__ == "__main__":
    import pefile
    import PySide6
    qt = pefile.PE(str(Path(PySide6.__file__).parent / "Qt6Core.dll"))
    icu = pefile.PE("Z:/opt/icu-runtime/icuuc74.dll")
    exports = {entry.name.decode("ascii") for entry in icu.DIRECTORY_ENTRY_EXPORT.symbols if entry.name}
    Path("Z:/tmp/icu-forwarder.def").write_text(forwarding_definition(required_symbols(qt), exports), encoding="ascii")
