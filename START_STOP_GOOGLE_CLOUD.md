# Stop and start the Treasure Hunt test server

This guide is for the **Treasure Hunt** Google Cloud project, VM
`instance-20261206-141158` in zone `asia-south1-a`. The app is installed at
`/opt/p27/Treasure-Hunt-Event`; its services are `postgresql`, `p27`, and
`caddy`.

## Stop testing now

1. If Mission Control shows the hunt as **running**, click **Pause** and check
   that the timer says **PAUSED**. This preserves the remaining game time.
   Closing the site or stopping the VM without pausing does not stop the
   server's deadline.
2. In Google Cloud Console, select the **Treasure Hunt** project and open
   **Compute Engine → VM instances**.
3. Select `instance-20261206-141158`, click **Stop**, and confirm. Wait until
   its status is **Stopped**. Do **not** choose **Delete** or **Reset**.

Stopping `p27` or Caddy with `systemctl` alone leaves the VM running. Stopping
the VM stops CPU charges, while its attached persistent disk can still incur
storage charges covered by available trial credit. The database, source code,
and service configuration remain on the persistent disk.

## Start testing later

1. Go to **Compute Engine → VM instances** in the same project.
2. Select `instance-20261206-141158` and click **Start**. Wait for the green
   running status, then click **SSH**.
3. Check the services and local API:

   ```bash
   systemctl is-active postgresql caddy p27
   curl -fsS http://127.0.0.1:8000/api/health
   ```

   The three services should report `active`; the health check should return
   `{"ok":true}`. If a service is inactive, run
   `sudo systemctl start postgresql caddy p27` and check again. To see why a
   service failed, run `sudo journalctl -u p27 -n 50 --no-pager` or replace
   `p27` with `caddy` or `postgresql`.

4. Check the VM's **External IP** on the VM instances page. In SSH, calculate
   its current web address. If the IP changed, the old `*.sslip.io` address
   will no longer reach this VM:

   ```bash
   P27_PUBLIC_IP=$(curl -fsS -H 'Metadata-Flavor: Google' \
     http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)
   P27_DOMAIN="$(printf '%s' "$P27_PUBLIC_IP" | tr '.' '-').sslip.io"
   echo "https://$P27_DOMAIN/team"
   ```

   Compare the domain with the first line of `/etc/caddy/Caddyfile`:

   ```bash
   sudo head -n 5 /etc/caddy/Caddyfile
   ```

   If the domain differs, run `sudo nano /etc/caddy/Caddyfile` and replace
   **only the old hostname** with the new `$P27_DOMAIN` shown above. Keep the
   `reverse_proxy 127.0.0.1:8000` line and any other settings. Then run:

   ```bash
   sudo caddy validate --config /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   curl -fsS "https://$P27_DOMAIN/api/health"
   ```

   The last command should return `{"ok":true}`. HTTPS certificate issuance
   may take a short time after a hostname change; retry the check if needed.

5. Open `https://NEW-DOMAIN/team` and `https://NEW-DOMAIN/organizer` on your
   phones. Use the new URL printed in step 4. Log in again if necessary.
   From Mission Control, click **Resume** when ready to continue the paused
   hunt. Team progress and remaining time are held in PostgreSQL.

## Keep in mind

- **Pause** holds the game clock. **Stop** holds the VM. For a testing break,
  do both in that order.
- **Restart Hunt** resets the clock but **does not erase team progress**.
  Avoid it when you intend to continue the same test.
- If the VM's external IP changes, previously shared `sslip.io` web links
  must be replaced. The QR token contents remain the same.
- Keep the team PINs, QR print list, and organizer password private. Never
  paste them into chat or commit them to Git.

Google Cloud references: [stop/start a VM](https://docs.cloud.google.com/compute/docs/instances/stop-start-instance),
[what a stopped VM retains and costs](https://docs.cloud.google.com/compute/docs/instances/suspend-stop-reset-instances-overview).
