"""Test fake experiment validation script.

Ensures the fake provider validation script can be imported and run successfully.
"""

import subprocess
import sys
from pathlib import Path


def test_fake_experiment_script_runs():
    """Verify the fake experiment validation script executes without errors."""
    script = Path(__file__).parent.parent / "benchmarks" / "test_fake_experiment.py"
    assert script.exists(), f"Script not found: {script}"

    result = subprocess.run(
        [sys.executable, str(script)],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, (
        f"Script failed with code {result.returncode}\n"
        f"STDOUT:\n{result.stdout}\n"
        f"STDERR:\n{result.stderr}"
    )

    # Check expected output markers
    assert "Fake Provider Validation" in result.stdout
    assert "Config serialization OK" in result.stdout
    assert "Order assignment OK" in result.stdout
    assert "JSONL serialization OK" in result.stdout
    assert "Completeness audit OK" in result.stdout
    assert "Risk difference CI OK" in result.stdout
    assert "All fake provider validations passed" in result.stdout
