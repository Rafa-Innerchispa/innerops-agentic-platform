# AMD post-incident boot checklist (USB / power loss)

1. **Root on internal NVMe/LVM** — `lsblk` must show `/` on `ubuntu--vg-ubuntu--lv`, not a USB disk.
2. **UEFI boot order** — internal SSD first; USB storage boot **disabled** for production.
3. **`192.168.1.5`** on the Asus NIC (`ralfiia-amd`); verify `ssh rlopez@192.168.1.5`.
4. **Timers** — `inneros-ha-liveness.timer` and `ralfia-mcp.service` active.
5. **Fleet SHA** — match Intel: `cat ~/inneros/inneros_core/platform/.runtime_git_sha`.

Run from Intel:
```bash
ssh rlopez@192.168.1.5 'findmnt /; systemctl --user is-active inneros-ha-liveness.timer ralfia-mcp.service'
```