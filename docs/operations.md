# Operations and recovery

## Services and health

```bash
systemctl status budenkiln-web budenkiln-controller nginx budenkiln-network
journalctl -u budenkiln-web -u budenkiln-controller
sudo systemctl restart budenkiln-web
```

A web restart preserves the controller process and running curve. A controller
restart starts idle and does not resume saved programs. The shutdown API exits
the controller cleanly; start `budenkiln-controller` again to accept new curves.
Keep any retained legacy combined service stopped while production is running.

`/health/live` checks Django alone. `/health/ready` checks the controller thread
and reports `real` or `mock` mode; it does not sample the probe. Controller
requests have a two-second deadline and are never automatically retried: a
command may have executed before a reply was lost.

Polling access logs are disabled to limit SD writes. Application/controller errors
appear in the journal; proxy errors in `/var/log/nginx/error.log`.

## Configuration and filesystem

| Path | Purpose |
| --- | --- |
| `/opt/budenkiln/releases/` | Versioned application wheels, venvs, static assets and deployment files |
| `/opt/budenkiln/current` | Active release link, resolved once when each service starts |
| `/etc/budenkiln/web.env` | Django settings, private secret, hosts, database/static and RPC paths |
| `/etc/budenkiln/controller.env` | Explicit hardware mode, RPC endpoint and singleton lock |
| `/var/lib/budenkiln/db.sqlite3` | Saved curves and Django state |
| `/run/budenkiln-controller/` | Controller socket and lock |
| `/run/budenkiln-web/` | Gunicorn socket |
| `/etc/default/budenkiln-network` | Networking interface and hotspot profile |

Examples are in `deploy/config/`; secrets must be generated on the Pi. The web
account has no GPIO access. Only the web/controller accounts share the RPC group;
Nginx can reach the separate HTTP socket group.

Allowed hosts are configured in `web.env` and used to generate Nginx configuration
during preparation. Hostname access survives a DHCP-address change; update the
allowlist if access by the new literal IP is needed. Regenerate the proxy config
with preparation and apply configuration in a maintenance window.

## Backups and rollback

Deploy only while idle. Activation snapshots the database and managed
configuration in `/var/backups/budenkiln-server-<timestamp>`, including the settings
module, units, proxy config and launcher. These snapshots contain secrets and are
kept private. Keep previous releases and the corresponding backups together.

Activation failure attempts automatic recovery. For manual recovery, stop
Nginx/web/controller first, restore the matching SQLite backup and configuration,
point `current` at the previous release, reload systemd and start the services.
Use the candidate's `deployment/release_config.py restore <backup>/config` helper
to restore its captured configuration. Restoring an older database discards
changes made after that backup; do not mix an incompatible schema with old code.

Legacy first-install rollback may use the original Pi checkout and venv. Git
history retains its old launcher/configuration sources; they are intentionally
absent from current source. Networking recovery is described separately in
[networking](networking.md).
