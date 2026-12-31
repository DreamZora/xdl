"""Compatibility entry point for phase 53d."""
from extensions.ice40.product.engine.driver import check_period, digest, load, main, run

__all__ = ["check_period", "digest", "load", "main", "run"]

if __name__ == "__main__":
    raise SystemExit(main())
