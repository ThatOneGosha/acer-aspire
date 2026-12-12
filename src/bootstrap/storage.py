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
    click.echo("Mounting subvolumes and boot...")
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

    # 4. Install Void Linux Base System (glibc; append /musl if on musl)
    click.echo("Installing Void Linux...")
    repo = "https://repo-default.voidlinux.org/current"

    keys_dir = target / "var/db/xbps/keys"
    keys_dir.mkdir(parents=True, exist_ok=True)
    for key in Path("/var/db/xbps/keys").glob("*.plist"):
        shutil.copy(key, keys_dir)

    cmd.xbps_install(
        "-S",
        "-y",
        "--force",
        "-R",
        repo,
        "-r",
        str(target),
        "base-system",
        "btrfs-progs",
        "syslinux",
    )

    # 5. Generate /etc/fstab
    root_uuid = cmd.blkid("-s", "UUID", "-o", "value", str(root_part)).strip()
    boot_uuid = cmd.blkid("-s", "UUID", "-o", "value", str(boot_part)).strip()

    (target / "etc/fstab").write_text(
        f"UUID={root_uuid} / btrfs {btrfs_opts},subvol=@root 0 1\n"
        f"UUID={root_uuid} /home btrfs {btrfs_opts},subvol=@home 0 2\n"
        f"UUID={root_uuid} /projects btrfs {btrfs_opts},subvol=@projects 0 2\n"
        f"UUID={root_uuid} /.snapshots btrfs {btrfs_opts},subvol=@snapshots 0 2\n"
        f"UUID={boot_uuid} /boot vfat defaults 0 2\n"
        f"tmpfs /tmp tmpfs defaults,nosuid,nodev 0 0\n"
    )

    # 6. Install extlinux Bootloader (No GRUB, no chroot)
    click.echo("Installing extlinux...")
    extlinux_dir = target / "boot/extlinux"
    extlinux_dir.mkdir(parents=True, exist_ok=True)
    cmd.extlinux("--install", str(extlinux_dir))
    cmd.dd(
        f"if={target}/usr/lib/syslinux/mbr.bin",
        f"of={disk}",
        "bs=440",
        "count=1",
        "conv=notrunc",
    )

    # 7. Configure System & Generate Initramfs
    (target / "etc/hostname").write_text("void-box\n")
    chroot = cmd.chroot[str(target)]
    (chroot["/bin/sh", "-c", "echo 'root:void' | chpasswd"])()
    chroot("xbps-reconfigure", "-fa")

    # Find installed kernel & initramfs versions and write extlinux.conf
    vmlinuz = next((target / "boot").glob("vmlinuz-*")).name
    initramfs = next((target / "boot").glob("initramfs-*")).name

    (extlinux_dir / "extlinux.conf").write_text(
        "DEFAULT void\n"
        "PROMPT 0\n"
        "TIMEOUT 10\n"
        "LABEL void\n"
        f"    LINUX /{vmlinuz}\n"
        f"    INITRD /{initramfs}\n"
        f"    APPEND root=UUID={root_uuid} rootflags=subvol=@root rw\n"
    )

    cmd.umount("-R", str(target))
    click.echo("Done! Reboot into Void Linux (root / void).")
