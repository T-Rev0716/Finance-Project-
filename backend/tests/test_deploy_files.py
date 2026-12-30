"""Railway may build the backend from either of the two Dockerfiles."""
from tests.conftest import REPO_ROOT


def _steps(name: str) -> list[str]:
    lines = (REPO_ROOT / name).read_text(encoding="utf-8").splitlines()
    return [line for line in lines if not line.startswith("#")]


def test_both_dockerfiles_build_the_same_image():
    assert _steps("Dockerfile") == _steps("backend/Dockerfile")
