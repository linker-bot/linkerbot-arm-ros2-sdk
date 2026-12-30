"""Pin only the Docker build context to its two locally built wheels."""

import os
import re
from pathlib import Path

from packaging.utils import parse_wheel_filename


def pin_sources(ros, wheels, distro):
    pins = {}
    requirements = []
    for name, extra in (("linkerbot-arm", "test"), ("linkerbot-transport", "can")):
        matches = list(wheels.glob(name.replace("-", "_") + "-*.whl"))
        if len(matches) != 1:
            raise ValueError(f"Expected one source wheel for {name}, found {matches}")
        wheel = matches[0]
        _, version, _, _ = parse_wheel_filename(wheel.name)
        pins[name] = str(version)
        requirements.append(f"{wheel}[{extra}]")

    # pip resolves both the distro constraints and the ROS package metadata.
    # Keep the existing extras and all non-SDK requirements intact.
    for path in (ros / "constraints" / f"ros-{distro}.txt", ros / "setup.py"):
        text = path.read_text()
        for name, version in pins.items():
            text, count = re.subn(
                rf'({name}(?:\[can\])?==)[^"\s]+', rf"\g<1>{version}", text
            )
            if count != 1:
                raise ValueError(f"Expected exactly one pin for {name} in {path}")
        path.write_text(text)
    (wheels / "requirements.txt").write_text("\n".join(requirements) + "\n")
    (wheels / "versions.txt").write_text(" ".join(pins.values()) + "\n")


if __name__ == "__main__":
    pin_sources(
        Path("/opt/src/ros2"), Path("/opt/source-wheels"), os.environ["ROS_DISTRO"]
    )
