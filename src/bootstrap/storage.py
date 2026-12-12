'''from collections.abc import Sequence
from pathlib import Path

import click
from plumbum import cmd


def partition_disk(disk: Path) -> None:
    layout = """
    label: dos
    size=512MiB, type=c, bootable
    type=linux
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
    cmd.mount("-o", "defaults,subvol=@root", root_part, "/mnt")
    create_mountpoints(Path("/mnt"), ("home", "projects", ".snapshots"))
    cmd.umount("/mnt")
'''

from collections.abc import Sequence
from pathlib import Path
import shutil
import subprocess

import click
from plumbum import cmd


def partition_disk(disk: Path) -> None:
    layout = """
    label: dos
    size=512MiB, type=c, bootable
    type=linux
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
    boot_part = Path(f"{disk}-part1")
    root_part = Path(f"{disk}-part2")
    target = Path("/mnt")

    if not yes:
        prompt = f"Partition disk {disk}? All data will be lost."
        click.confirm(prompt, abort=True)

    # 1. Partition & Format
    click.echo(f"Partitioning storage {disk}...")
    partition_disk(disk)
    cmd.mkfs_vfat("-F", "32", str(boot_part))
    cmd.mkfs_btrfs("-f", str(root_part))

    # 2. Create Subvolumes
    click.echo(f"Deploying btrfs for {root_part}...")
    cmd.mount(str(root_part), str(target))
    create_subvolumes(target, ["@root", "@home", "@projects", "@snapshots"])
    cmd.umount(str(target))

    # 3. Mount Subvolumes & Boot
    click.echo("Mounting subvolumes and boot partition...")
    btrfs_opts = "rw,noatime,compress=zstd,space_cache=v2"
    cmd.mount("-o", f"{btrfs_opts},subvol=@root", str(root_part), str(target))
    create_mountpoints(target, ["boot", "home", "projects", ".snapshots"])

    cmd.mount("-o", f"{btrfs_opts},subvol=@home", str(root_part), str(target / "home"))
    cmd.mount(
        "-o", f"{btrfs_opts},subvol=@projects", str(root_part), str(target / "projects")
    )
    cmd.mount(
        "-o",
        f"{btrfs_opts},subvol=@snapshots",
        str(root_part),
        str(target / ".snapshots"),
    )
    cmd.mount(str(boot_part), str(target / "boot"))

    # 4. Install Void Linux Base System
    click.echo("Installing Void Linux base system...")
    repo = "https://repo-default.voidlinux.org/current"
    keys_dir = target / "var/db/xbps/keys"
    keys_dir.mkdir(parents=True, exist_ok=True)
    for key in Path("/var/db/xbps/keys").glob("*.plist"):
        shutil.copy(key, keys_dir)

    subprocess.run(
        [
            "xbps-install",
            "-S",
            "-y",
            "-R",
            repo,
            "-r",
            str(target),
            "base-system",
            "btrfs-progs",
            "grub",
        ],
        check=True,
    )

    # 5. Generate /etc/fstab
    click.echo("Generating /etc/fstab...")
    root_uuid = cmd.blkid("-s", "UUID", "-o", "value", str(root_part)).strip()
    boot_uuid = cmd.blkid("-s", "UUID", "-o", "value", str(boot_part)).strip()

    fstab = f"""UUID={root_uuid} / btrfs {btrfs_opts},subvol=@root 0 1
UUID={root_uuid} /home btrfs {btrfs_opts},subvol=@home 0 2
UUID={root_uuid} /projects btrfs {btrfs_opts},subvol=@projects 0 2
UUID={root_uuid} /.snapshots btrfs {btrfs_opts},subvol=@snapshots 0 2
UUID={boot_uuid} /boot vfat defaults 0 2
tmpfs /tmp tmpfs defaults,nosuid,nodev 0 0
"""
    (target / "etc/fstab").write_text(fstab)

    # 6. Chroot Setup & Bootloader Installation
    click.echo("Installing GRUB and configuring system...")
    for vfs in ["dev", "proc", "sys"]:
        (target / vfs).mkdir(exist_ok=True)
        cmd.mount("--rbind", f"/{vfs}", str(target / vfs))

    subprocess.run(
        ["chroot", str(target), "/bin/sh", "-c", "echo 'root:void' | chpasswd"],
        check=True,
    )
    subprocess.run(
        ["chroot", str(target), "/bin/sh", "-c", "echo 'void-box' > /etc/hostname"],
        check=True,
    )
    subprocess.run(
        [
            "chroot",
            str(target),
            "/bin/sh",
            "-c",
            f"grub-install --target=i386-pc {disk}",
        ],
        check=True,
    )
    subprocess.run(
        ["chroot", str(target), "/bin/sh", "-c", "xbps-reconfigure -fa"], check=True
    )

    for vfs in ["sys", "proc", "dev"]:
        subprocess.run(["umount", "-R", str(target / vfs)], check=False)
    subprocess.run(["umount", "-R", str(target)], check=False)

    click.echo("Bootstrap complete! Reboot into your new system (root / void).")
