#!/usr/bin/env python3
"""Validate Conch CRI ImageService against a real conchd instance."""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import dataclass
from typing import Any


def find_image(document: dict[str, Any], image_ref: str) -> dict[str, Any] | None:
    for image in document.get("images") or []:
        references = [image.get("id", "")]
        references.extend(image.get("repoTags") or [])
        references.extend(image.get("repoDigests") or [])
        if image_ref in references:
            return image
    return None


def image_references(image: dict[str, Any]) -> set[str]:
    references = {image.get("id", "")}
    references.update(image.get("repoTags") or [])
    references.update(image.get("repoDigests") or [])
    references.discard("")
    return references


def validate_image(image: dict[str, Any], image_ref: str) -> str:
    assert image, f"image {image_ref!r} is missing from ListImages"
    image_id = image.get("id", "")
    assert image_id.startswith("sha256:"), f"unexpected image id: {image_id!r}"
    assert image_ref in (image.get("repoTags") or []), (
        f"image {image_ref!r} is missing from repoTags: {image.get('repoTags')!r}"
    )
    assert int(image.get("size") or 0) > 0, "CRI image must report a positive size"

    repo_digests = image.get("repoDigests") or []
    assert repo_digests, f"image {image_ref!r} has no repoDigests"
    expected_suffix = f"@{image_id}"
    repo_digest = next(
        (item for item in repo_digests if item.endswith(expected_suffix)),
        "",
    )
    assert repo_digest, (
        f"repoDigests {repo_digests!r} do not contain image id {image_id!r}"
    )
    return repo_digest


def validate_inspect(
    document: dict[str, Any],
    image_ref: str,
    expected_kind: str,
    expected_components: set[str],
) -> None:
    status = document.get("status") or {}
    references = [status.get("id", "")]
    references.extend(status.get("repoTags") or [])
    references.extend(status.get("repoDigests") or [])
    assert image_ref in references, (
        f"ImageStatus for {image_ref!r} returned different references: {references!r}"
    )

    raw_info = (document.get("info") or {}).get("conch", "")
    assert raw_info, "verbose ImageStatus response has no conch info"
    info = json.loads(raw_info) if isinstance(raw_info, str) else raw_info
    assert isinstance(info, dict), f"invalid conch ImageStatus info: {info!r}"
    assert info.get("kind") == expected_kind, (
        f"ImageStatus kind is {info.get('kind')!r}, expected {expected_kind!r}"
    )
    components = set(info.get("components") or [])
    assert components == expected_components, (
        f"ImageStatus components are {sorted(components)!r}, "
        f"expected {sorted(expected_components)!r}"
    )


def validate_version(output: str) -> None:
    fields = {}
    for line in output.splitlines():
        key, separator, value = line.partition(":")
        if separator:
            fields[key.strip()] = value.strip()
    assert fields.get("RuntimeName") == "conch", (
        f"unexpected runtime name: {fields.get('RuntimeName')!r}"
    )
    assert fields.get("RuntimeApiVersion") == "v1", (
        f"unexpected CRI API version: {fields.get('RuntimeApiVersion')!r}"
    )


def parse_pull_image_ref(output: str) -> str:
    prefix = "Image is up to date for "
    image_ref = next(
        (line[len(prefix) :].strip() for line in output.splitlines() if line.startswith(prefix)),
        "",
    )
    assert image_ref.startswith("sha256:"), (
        f"PullImage did not return a digest imageRef: {output!r}"
    )
    return image_ref


@dataclass(frozen=True)
class Crictl:
    endpoint: str
    timeout: str
    binary: str = "crictl"

    def command(self, *args: str) -> list[str]:
        return [
            self.binary,
            "--runtime-endpoint",
            self.endpoint,
            "--image-endpoint",
            self.endpoint,
            "--timeout",
            self.timeout,
            *args,
        ]

    def run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        command = self.command(*args)
        print(f"+ {' '.join(command)}", flush=True)
        result = subprocess.run(command, text=True, capture_output=True, check=False)
        if result.stdout:
            print(result.stdout.rstrip())
        if result.stderr:
            print(result.stderr.rstrip())
        if check and result.returncode != 0:
            raise RuntimeError(f"crictl exited with status {result.returncode}: {' '.join(command)}")
        return result

    def json(self, *args: str) -> dict[str, Any]:
        result = self.run(*args)
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"crictl returned invalid JSON for {args!r}: {result.stdout!r}") from exc


def expected_components(kind: str) -> set[str]:
    if kind == "sandbox-base":
        return {"rootfs", "sandbox"}
    if kind == "sandbox-snapshot":
        return {"rootfs", "sandbox", "mem-snapshot"}
    raise ValueError(f"unsupported expected image kind: {kind}")


def run_test(endpoint: str, image_ref: str, kind: str, timeout: str) -> None:
    client = Crictl(endpoint=endpoint, timeout=timeout)

    validate_version(client.run("version").stdout)

    pull_image_ref = parse_pull_image_ref(client.run("pull", image_ref).stdout)

    images = client.json("images", "--output", "json")
    image = find_image(images, image_ref)
    repo_digest = validate_image(image or {}, image_ref)
    assert image and pull_image_ref == image.get("id"), (
        f"PullImage returned {pull_image_ref!r}, but ListImages reported {image.get('id')!r}"
    )
    references_before_remove = image_references(image)

    components = expected_components(kind)
    validate_inspect(
        client.json("inspecti", "--output", "json", image_ref),
        image_ref,
        expected_kind=kind,
        expected_components=components,
    )
    validate_inspect(
        client.json("inspecti", "--output", "json", repo_digest),
        repo_digest,
        expected_kind=kind,
        expected_components=components,
    )
    validate_inspect(
        client.json("inspecti", "--output", "json", pull_image_ref),
        pull_image_ref,
        expected_kind=kind,
        expected_components=components,
    )

    client.run("rmi", image_ref)
    remaining = client.json("images", "--output", "json")
    for removed_ref in sorted(references_before_remove):
        assert find_image(remaining, removed_ref) is None, (
            f"image {removed_ref!r} is still visible after RemoveImage"
        )
        missing = client.run("inspecti", "--output", "json", removed_ref, check=False)
        assert missing.returncode != 0, (
            f"ImageStatus unexpectedly found removed image {removed_ref!r}"
        )
    print("Conch CRI ImageService E2E passed", flush=True)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--endpoint", required=True, help="CRI endpoint, for example unix:///run/conch-cri.sock")
    parser.add_argument("--image", required=True, help="Conch image reference to pull and remove")
    parser.add_argument(
        "--expected-kind",
        choices=("sandbox-base", "sandbox-snapshot"),
        default="sandbox-base",
    )
    parser.add_argument("--timeout", default="15m", help="crictl request timeout")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    run_test(args.endpoint, args.image, args.expected_kind, args.timeout)


if __name__ == "__main__":
    main()
