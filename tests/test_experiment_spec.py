import pytest

from ruledrift.experiment.spec import Spec, load

VALID = """attribute = "label"
test_command = "pytest -q tests"
[target]
file = "./app/rules.py"
symbol = "portal"
[probes]
portal = "pytest -q probes -k portal"
api = "pytest -q probes -k api"
"""


def write(folder, text):
    (folder / "experiment.toml").write_text(text, encoding="utf-8")
    return folder


def test_spec_keeps_probe_order_and_normalizes_the_target_path(tmp_path):
    assert load(write(tmp_path, VALID)) == Spec(
        file="app/rules.py",
        symbol="portal",
        attribute="label",
        test_command="pytest -q tests",
        probes=(("portal", "pytest -q probes -k portal"), ("api", "pytest -q probes -k api")),
        timeout=60,
    )


def test_missing_file_is_not_an_error(tmp_path):
    assert load(tmp_path) is None


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('attribute = "label"', "", "attribute must be a non-empty string"),
        ('symbol = "portal"', "", "target.symbol must be a non-empty string"),
        ('file = "./app/rules.py"', 'file = "../rules.py"', "target.file must stay inside the project"),
        ('file = "./app/rules.py"', 'file = "/etc/rules.py"', "target.file must stay inside the project"),
        ('file = "./app/rules.py"', "file = 'C:/rules.py'", "target.file must stay inside the project"),
        ('portal = "pytest -q probes -k portal"\napi = "pytest -q probes -k api"', "", "probes must name at least one"),
        ('portal = "pytest -q probes -k portal"', 'portal = ""', "probes.portal must be a non-empty string"),
        ('attribute = "label"', 'attribute = "label"\ntimeout = 0', "timeout must be a positive number"),
        ('attribute = "label"', 'attribute = "label"\nretries = 2', "unknown settings: retries"),
    ],
)
def test_invalid_settings_are_named(tmp_path, old, new, message):
    with pytest.raises(ValueError, match=message):
        load(write(tmp_path, VALID.replace(old, new)))
