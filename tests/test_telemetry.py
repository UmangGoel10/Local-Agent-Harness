import sys
import time

import pytest

from harness.telemetry import SystemSampler, parse_swap, parse_vm_stat

VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               10000.
Pages active:                            200000.
Pages inactive:                          190000.
Pages speculative:                         5000.
Pages wired down:                        150000.
Pages occupied by compressor:             50000.
"""


def test_parse_vm_stat_converts_pages_to_gb():
    m = parse_vm_stat(VM_STAT)
    assert m["wired_gb"] == pytest.approx(150000 * 16384 / 1e9, rel=1e-6)
    assert m["compressed_gb"] == pytest.approx(50000 * 16384 / 1e9, rel=1e-6)
    assert m["free_gb"] == pytest.approx(10000 * 16384 / 1e9, rel=1e-6)


def test_parse_swap():
    assert parse_swap("total = 2048.00M  used = 1035.25M  free = 1012.75M  (encrypted)") == pytest.approx(1.03525, rel=1e-3)


@pytest.mark.skipif(sys.platform != "darwin", reason="reads macOS vm_stat")
def test_sampler_thread_records_peaks():
    with SystemSampler(interval=0.05) as s:
        time.sleep(0.3)
    summary = s.summary()
    assert summary["samples"] >= 2
    assert summary["peak_wired_gb"] > 0
    assert "peak_swap_used_gb" in summary and "swap_growth_gb" in summary
