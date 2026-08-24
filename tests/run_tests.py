#!/usr/bin/env python3
"""
Tiny dependency-free test runner (no pytest install required).
Discovers test_*.py files in this directory, runs every test_* function,
reports pass/fail. Exit code 1 if anything failed.

Usage: python3 tests/run_tests.py
"""

import os
import sys
import traceback
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))


def load_module(path):
    name = os.path.splitext(os.path.basename(path))[0]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    test_files = sorted(
        f for f in os.listdir(HERE) if f.startswith("test_") and f.endswith(".py")
    )
    total = 0
    failed = 0
    for fname in test_files:
        module = load_module(os.path.join(HERE, fname))
        test_fns = [
            (n, getattr(module, n))
            for n in dir(module)
            if n.startswith("test_") and callable(getattr(module, n))
        ]
        for name, fn in test_fns:
            total += 1
            try:
                fn()
                print(f"PASS  {fname}::{name}")
            except AssertionError as e:
                failed += 1
                print(f"FAIL  {fname}::{name}: {e}")
            except Exception:
                failed += 1
                print(f"ERROR {fname}::{name}")
                traceback.print_exc()

    print(f"\n{total - failed}/{total} passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
