from __future__ import annotations

from tender_intel.db import Base, engine


def main() -> None:
    import tender_intel.models  # noqa: F401 - register tables

    Base.metadata.create_all(engine)
    print("schema created")


if __name__ == "__main__":
    main()
