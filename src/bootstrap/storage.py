from collections.abc import Sequence
from pathlib import Path

import click
from plumbum import cmd


def partition_disk(disk: Path) -> None:
    layout = """
    label: gpt
    name=bios, size=1MiB, type=bios
    name=root, type=linux
    """
    cmd.wipefs("-a", "-f", str(disk))
    (cmd.sfdisk["-w", "always", "-W", "always", str(disk)] << layout).run()
    cmd.partprobe(str(disk))
    cmd.udevadm("settle")


def create_subvolumes(mount: Path, subvols: Sequence[str]) -> None:
    for sv in subvols:
        cmd.btrfs("subvolume", "create", str(mount / sv))


def create_mountpoints(mount: Path, mountpoints: Sequence[str]) -> None:
    for mountpoint in mountpoints:
        (mount / mountpoint).mkdir(parents=True, exist_ok=True)


def setup_storage(storage: dict, yes: bool = False) -> None:
    disk = Path("/dev/disk/by-id") / storage["id"]
    root_part = Path(f"{disk}-part2")

    if not yes:
        prompt = f"Partition disk {disk}? All data will be lost."
        click.confirm(prompt, abort=True)

    click.echo(f"Partitioning storage {disk}...")
    partition_disk(disk)

    click.echo(f"Deploying btrfs for {root_part}...")
    cmd.mkfs_btrfs("-f", root_part)
    cmd.mount(root_part, "/mnt")
    create_subvolumes(Path("/mnt"), ["@root", "@home", "@projects", "@snapshots"])
    cmd.umount("/mnt")
