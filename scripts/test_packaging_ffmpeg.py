#!/usr/bin/env python3
"""Packaging contract: ffmpeg must ship with the server package and the image.

BrainDump converts browser recordings (webm/ogg) to WAV before sending them to a
speech-to-text server, so a server package or image without ffmpeg fails every
voice capture with "[Errno 2] No such file or directory: 'ffmpeg'".
"""

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)


def read(relative: str) -> str:
    return (BASE / relative).read_text(encoding="utf-8")


def test_debian_package_depends_on_ffmpeg():
    bundle = read("scripts/release/build-full-bundle.sh")
    depends = [
        line.strip()
        for line in bundle.splitlines()
        if line.strip().startswith("Depends:")
    ]
    assert_true(len(depends) == 1, f"expected exactly one Depends line, found {depends}")
    packages = [entry.strip() for entry in depends[0].split(":", 1)[1].split(",")]
    assert_true("ffmpeg" in packages, f"the server .deb must depend on ffmpeg, got {packages}")


def test_docker_image_installs_ffmpeg_for_root_before_dropping_privileges():
    dockerfile = read("packaging/Dockerfile")
    install = [line for line in dockerfile.splitlines() if "apt-get install" in line]
    assert_true(install, "the Docker image never installs ffmpeg")
    assert_true(
        any("ffmpeg" in line for line in install),
        f"the apt-get install line must include ffmpeg, got {install}",
    )
    installed_at = dockerfile.index("apt-get install")
    user_at = dockerfile.find("\nUSER ")
    assert_true(
        user_at == -1 or installed_at < user_at,
        "ffmpeg must be installed before the image drops to the unprivileged user",
    )


def test_release_install_test_asserts_ffmpeg():
    script = read("scripts/release/install-and-test.sh")
    assert_true(
        "command -v ffmpeg" in script,
        "the release install test must fail when the installed package lacks ffmpeg",
    )


def main():
    tests = [
        test_debian_package_depends_on_ffmpeg,
        test_docker_image_installs_ffmpeg_for_root_before_dropping_privileges,
        test_release_install_test_asserts_ffmpeg,
    ]
    for test in tests:
        test()
        print(f"✅ {test.__name__}")
    print(f"\nPackaging ffmpeg contract passed: {len(tests)}/{len(tests)}")


if __name__ == "__main__":
    sys.exit(main())
