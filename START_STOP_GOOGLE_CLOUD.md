# Start and stop the Treasure Hunt server

Use your laptop browser to open [Google Cloud VM instances](https://console.cloud.google.com/compute/instances). Select project **Treasure Hunt** and VM `instance-20261206-141158` (`asia-south1-a`).

## Stop for now

1. If the hunt is running, open **Mission Control** and click **Pause**. Check that the timer says **PAUSED**. This saves the remaining time.
2. In **VM instances**, select `instance-20261206-141158` → **Stop**. Wait for **Stopped**. Do not delete the VM.

## Start next time

1. In **VM instances**, select the same VM → **Start**. Wait for **Running**, then click **SSH**.
2. In the SSH window, check the app:

   ```bash
   systemctl is-active postgresql caddy p27
   curl -fsS http://127.0.0.1:8000/api/health
   ```

   All three services should say `active`; the health response should be `{"ok":true}`. If a service is inactive, run:

   ```bash
   sudo systemctl start postgresql caddy p27
   ```

3. In **VM instances**, note the new **External IP**. In SSH, print the matching website address:

   ```bash
   P27_IP=$(curl -fsS -H 'Metadata-Flavor: Google' http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip)
   P27_DOMAIN="$(printf '%s' "$P27_IP" | tr '.' '-').sslip.io"
   echo "https://$P27_DOMAIN"
   sudo head -n 1 /etc/caddy/Caddyfile
   ```

   If the Caddyfile's first-line hostname differs from `$P27_DOMAIN`, run `sudo nano /etc/caddy/Caddyfile` and replace **only that hostname**. Save, then run:

   ```bash
   sudo caddy validate --config /etc/caddy/Caddyfile
   sudo systemctl reload caddy
   curl -fsS "https://$P27_DOMAIN/api/health"
   ```

4. Copy the URL printed in step 3 to your laptop or phones. Add `/organizer` for Mission Control or `/team` for participants. Click **Resume** in Mission Control when ready.
5. https://34-14-204-164.sslip.io/organizer
6. https://34-14-204-164.sslip.io/team

**Remember:** Pause the hunt before stopping the VM. Stopping the VM does not pause an unpaused game timer. The VM's disk and team progress remain, but disk storage can still use trial credit while the VM is stopped. The temporary public IP can change after a stop/start, so the old website link may stop working. [Google Cloud stop/start guidance](https://docs.cloud.google.com/compute/docs/instances/stop-start-instance)
