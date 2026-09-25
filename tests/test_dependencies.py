import pytest

from spectral_library_manager.core import dependencies


def test_parse_version_basic():
    assert dependencies.parse_version("1.23.0") == (1, 23, 0)


def test_parse_version_handles_prerelease_suffix():
    assert dependencies.parse_version("0.23rc1") == (0, 23, 1)


def test_parse_version_empty_string():
    assert dependencies.parse_version("unknown") == ()


@pytest.mark.parametrize(
    "installed,minimum,expected",
    [
        ("1.23.0", "1.23.0", True),
        ("1.24.0", "1.23.0", True),
        ("1.22.0", "1.23.0", False),
        ("2.0.0", "1.9.0", True),
        ("1.9.0", "1.10.0", False),  # numeric, not lexicographic, comparison
    ],
)
def test_version_satisfies(installed, minimum, expected):
    assert dependencies.version_satisfies(installed, minimum) is expected


def test_installed_version_for_numpy_itself():
    # numpy is a hard dependency of this test environment (see requirements-dev.txt)
    assert dependencies.installed_version("numpy") is not None


def test_installed_version_for_missing_package():
    assert dependencies.installed_version("this_package_does_not_exist_xyz") is None


def test_check_status_missing():
    req = dependencies.PackageRequirement("foo", "foo", "1.0.0")
    result = dependencies.check_status(req, None)
    assert result.status == "missing"
    assert result.needs_install


def test_check_status_ok():
    req = dependencies.PackageRequirement("foo", "foo", "1.0.0")
    result = dependencies.check_status(req, "2.0.0")
    assert result.status == "ok"
    assert not result.needs_install


def test_check_status_outdated():
    req = dependencies.PackageRequirement("foo", "foo", "2.0.0")
    result = dependencies.check_status(req, "1.0.0")
    assert result.status == "outdated"
    assert result.needs_install


def test_check_status_unknown_version_treated_as_ok():
    req = dependencies.PackageRequirement("foo", "foo", "99.0.0")
    result = dependencies.check_status(req, "unknown")
    assert result.status == "ok"


def test_check_current_env_covers_all_packages():
    results = dependencies.check_current_env()
    assert len(results) == len(dependencies.ALL_PACKAGES)
    names = {r.requirement.import_name for r in results}
    assert names == {p.import_name for p in dependencies.ALL_PACKAGES}


def test_required_and_optional_packages_disjoint():
    required_names = {p.import_name for p in dependencies.REQUIRED_PACKAGES}
    optional_names = {p.import_name for p in dependencies.OPTIONAL_PACKAGES}
    assert required_names.isdisjoint(optional_names)


def test_optional_packages_have_a_reason():
    for pkg in dependencies.OPTIONAL_PACKAGES:
        assert pkg.optional
        assert pkg.reason


def test_required_packages_are_not_optional():
    for pkg in dependencies.REQUIRED_PACKAGES:
        assert not pkg.optional
