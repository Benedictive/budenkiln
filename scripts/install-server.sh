#!/bin/bash
# prepare builds an inactive release; activate requires an explicitly idle kiln.
set -euo pipefail
[[ $EUID == 0 ]] || { echo 'Run with sudo.' >&2; exit 1; }
source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
action=${1:-}
artifact=${2:-}
[[ $action == prepare || $action == activate ]] || {
    echo 'Usage: install-server.sh prepare <wheel> | activate <release-directory> --idle-confirmed' >&2
    exit 2
}

if [[ $action == prepare ]]; then
    [[ -f $artifact ]] || { echo 'Wheel not found' >&2; exit 1; }
    for command in python3 nginx runuser; do command -v "$command" >/dev/null; done
    id budenkiln >/dev/null
    for group in budenkiln-rpc budenkiln-http; do
        getent group "$group" >/dev/null || groupadd --system "$group"
    done
    id budenkiln-web >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin budenkiln-web
    usermod -aG budenkiln-rpc budenkiln-web
    usermod -aG budenkiln-http www-data
    install -d -m 755 /opt/budenkiln/releases /usr/local/lib/budenkiln
    install -d -m 750 /etc/budenkiln
    install -d -m 700 -o budenkiln-web -g budenkiln-web /var/lib/budenkiln
    release=/opt/budenkiln/releases/r-$(cat "$artifact" "$source_dir/requirements/web.txt" "$source_dir/requirements/hardware.txt" | sha256sum | cut -c1-16)
    if [[ ! -f $release/.prepared ]]; then
        install -d -m 755 "$release"
        python3 -m venv --system-site-packages "$release/venv"
        "$release/venv/bin/pip" --no-input install -r "$source_dir/requirements/pi.txt"
        "$release/venv/bin/pip" --no-input install --no-deps "$artifact"
    fi
    export release
    python3 - <<'PY'
import ipaddress, os, pathlib, re, secrets, subprocess
config = pathlib.Path('/etc/budenkiln')
hosts = ['budenkiln', 'budenkiln.local', 'budenkiln.fritz.box', 'localhost', '127.0.0.1', '10.42.0.1']
for item in subprocess.check_output(['hostname', '-I'], text=True).split():
    addr = ipaddress.ip_address(item)
    hosts.append(f'[{addr}]' if addr.version == 6 else str(addr))
web = config / 'web.env'
if not web.exists():
    web.write_text('DJANGO_SETTINGS_MODULE=budenkiln.config.settings.production\n'
                   f'BUDENKILN_SECRET_KEY={secrets.token_hex(32)}\n'
                   f'BUDENKILN_ALLOWED_HOSTS={",".join(dict.fromkeys(hosts))}\n'
                   'BUDENKILN_DATABASE=/var/lib/budenkiln/db.sqlite3\n'
                   'BUDENKILN_STATIC_ROOT=/opt/budenkiln/current/static\n'
                   'BUDENKILN_RPC_ENDPOINT=ipc:///run/budenkiln-controller/controller.sock\n')
controller = config / 'controller.env'
if not controller.exists():
    controller.write_text('BUDENKILN_HARDWARE=real\n'
                          'BUDENKILN_RPC_ENDPOINT=ipc:///run/budenkiln-controller/controller.sock\n'
                          'BUDENKILN_CONTROLLER_LOCK=/run/budenkiln-controller/controller.lock\n')
PY
    chown root:budenkiln-http /etc/budenkiln/web.env
    chown root:budenkiln-rpc /etc/budenkiln/controller.env
    chmod 640 /etc/budenkiln/*.env
    # systemd reads environment files before dropping privileges; the directory
    # itself remains root-only to service users.
    set -a
    . /etc/budenkiln/web.env
    set +a
    export DJANGO_SETTINGS_MODULE=budenkiln.config.settings.production
    export BUDENKILN_STATIC_ROOT="$release/static"
    "$release/venv/bin/budenkiln-manage" collectstatic --noinput
    "$release/venv/bin/budenkiln-manage" check --deploy
    install -d -m 755 "$release/deployment"
    install -m 755 "$source_dir/scripts/run-release" "$release/deployment/"
    install -m 644 "$source_dir/scripts/install-server.sh" "$source_dir/scripts/release_config.py" \
        "$source_dir/deploy/systemd/budenkiln-web.service" \
        "$source_dir/deploy/systemd/budenkiln-controller.service" \
        "$source_dir/deploy/nginx/nginx-budenkiln.conf" "$release/deployment/"
    # Prepare the private nginx config, but do not install its service override yet.
    export source_dir
    python3 - <<'PY'
import os, pathlib, re
hosts = os.environ['BUDENKILN_ALLOWED_HOSTS'].split(',')
if any(not re.fullmatch(r'[A-Za-z0-9_.:\[\]-]+', host) for host in hosts):
    raise SystemExit('Invalid allowed host; refusing to generate nginx configuration')
template = pathlib.Path(os.environ['source_dir'], 'deploy/nginx/nginx.conf.in').read_text()
pathlib.Path(os.environ['release'], 'deployment/nginx.conf').write_text(template.replace('@HOSTS@', ' '.join(hosts)))
PY
    nginx -t -c "$release/deployment/nginx.conf"
    install -m 644 "$artifact" "$source_dir/requirements/web.txt" "$source_dir/requirements/hardware.txt" "$release/"
    "$release/venv/bin/pip" freeze --local > "$release/installed.txt"
    touch "$release/.prepared"
    echo "Prepared $release. No running kiln or web service was restarted."
    exit
fi

[[ ${3:-} == --idle-confirmed ]] || { echo 'Refusing activation: confirm the kiln is idle first.' >&2; exit 1; }
release=$(readlink -f -- "$artifact")
[[ $release == /opt/budenkiln/releases/* && -f $release/.prepared ]] || { echo 'Not a prepared release' >&2; exit 1; }
backup=/var/backups/budenkiln-server-$(date +%Y%m%dT%H%M%S)
install -d -m 700 "$backup"
previous=$(readlink -f /opt/budenkiln/current || true)
python3 "$release/deployment/release_config.py" capture "$backup/config"
legacy_was_active=no
systemctl is-active --quiet budenkiln.service && legacy_was_active=yes

rollback() {
    trap - ERR
    echo "Activation failed; restoring previous service. Backup: $backup" >&2
    systemctl stop nginx budenkiln-web.service budenkiln-controller.service || true
    if [[ -f $backup/state.sqlite3 ]]; then
        cp "$backup/state.sqlite3" /var/lib/budenkiln/db.sqlite3
        chown budenkiln-web:budenkiln-web /var/lib/budenkiln/db.sqlite3
        chmod 600 /var/lib/budenkiln/db.sqlite3
    fi
    python3 "$release/deployment/release_config.py" restore "$backup/config" || true
    systemctl daemon-reload
    if [[ -n $previous && -f $previous/.prepared ]]; then
        ln -sfn "$previous" /opt/budenkiln/current
        systemctl start budenkiln-controller.service budenkiln-web.service nginx || true
    elif [[ $legacy_was_active == yes ]]; then
        rm -f /opt/budenkiln/current
        systemctl disable budenkiln-controller.service budenkiln-web.service nginx || true
        systemctl enable --now budenkiln.service || true
    fi
    exit 1
}
trap rollback ERR
for service in budenkiln.service budenkiln-web.service budenkiln-controller.service nginx; do
    if systemctl is-active --quiet "$service"; then systemctl stop "$service"; fi
done
export backup
python3 - <<'PY'
import os, pathlib, sqlite3
dest = pathlib.Path('/var/lib/budenkiln/db.sqlite3')
source = dest if dest.exists() else pathlib.Path(os.environ.get('LEGACY_DATABASE', '/home/budenkiln/budenkiln/kiln/db.sqlite3'))
if source.exists():
    with sqlite3.connect(f'file:{source}?mode=ro', uri=True) as src, sqlite3.connect(os.environ['backup']+'/state.sqlite3') as copy:
        src.backup(copy)
    if source != dest:
        with sqlite3.connect(f'file:{source}?mode=ro', uri=True) as src, sqlite3.connect(dest) as copy:
            src.backup(copy)
PY
touch /var/lib/budenkiln/db.sqlite3
chown budenkiln-web:budenkiln-web /var/lib/budenkiln/db.sqlite3
chmod 600 /var/lib/budenkiln/db.sqlite3
install -m 755 "$release/deployment/run-release" /usr/local/lib/budenkiln/run-release
install -m 644 "$release/deployment/budenkiln-web.service" "$release/deployment/budenkiln-controller.service" /etc/systemd/system/
install -m 644 "$release/deployment/nginx.conf" /etc/budenkiln/nginx.conf
python3 "$release/deployment/release_config.py" migrate /etc/budenkiln/web.env
ln -sfn "$release" /opt/budenkiln/current
set -a
. /etc/budenkiln/web.env
set +a
export BUDENKILN_STATIC_ROOT="$release/static"
runuser -u budenkiln-web -- "$release/venv/bin/budenkiln-manage" migrate --noinput
install -d -m 755 /etc/systemd/system/nginx.service.d
install -m 644 "$release/deployment/nginx-budenkiln.conf" /etc/systemd/system/nginx.service.d/budenkiln.conf
systemctl daemon-reload
systemctl enable budenkiln-controller.service budenkiln-web.service nginx
systemctl start budenkiln-controller.service budenkiln-web.service nginx
python3 - <<'PY'
import time, urllib.request
for attempt in range(15):
    try:
        request = urllib.request.Request('http://127.0.0.1/health/ready', headers={'Host':'budenkiln'})
        with urllib.request.urlopen(request, timeout=3) as response:
            if response.status == 200:
                break
    except OSError:
        time.sleep(1)
else:
    raise SystemExit('Readiness check failed')
PY
if systemctl cat budenkiln.service >/dev/null 2>&1; then
    systemctl disable budenkiln.service
fi
trap - ERR
echo "Activated $release. Database backup: $backup"
