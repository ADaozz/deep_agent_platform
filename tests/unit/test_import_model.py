"""The offline model importer normalizes operator-supplied token counts before publishing a profile."""

import pytest

from scripts import import_model


def test_model_import_normalizes_context_units_without_rounding_or_accepting_arbitrary_text():
    assert import_model.context_tokens("1m") == 1_000_000
    assert import_model.context_tokens("128K") == 128_000
    assert import_model.context_tokens(64_000) == 64_000
    assert import_model.context_tokens("0") == 0
    for value in ("", "1.8m", "256kb", "none", "3k+5k", True, -1):
        with pytest.raises(ValueError):
            import_model.context_tokens(value)
