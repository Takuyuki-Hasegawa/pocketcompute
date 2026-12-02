#!/data/data/com.termux/files/usr/bin/sh
# PocketCompute: one-time setup inside Termux.
# Run while the phone is plugged into a PC running `python -m pocketcompute serve`:
#   curl -fsSL http://127.0.0.1:8765/setup.sh | sh
set -e
echo "[1/3] installing Python (needs internet once)..."
pkg update -y >/dev/null 2>&1 || true
pkg install -y python python-numpy
echo "[2/3] fetching the worker from the PC..."
mkdir -p ~/pocketcompute
curl -fsSL http://127.0.0.1:8765/pyworker.py -o ~/pocketcompute/pyworker.py
cat > ~/pocketcompute/start.sh <<'EOS'
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock 2>/dev/null || true
exec python ~/pocketcompute/pyworker.py
EOS
chmod +x ~/pocketcompute/start.sh
# start automatically whenever Termux opens
grep -q pocketcompute ~/.bashrc 2>/dev/null || \
  echo '[ -z "$POCKET_STARTED" ] && export POCKET_STARTED=1 && ~/pocketcompute/start.sh &' >> ~/.bashrc
echo "[3/3] starting the worker. Keep Termux running (you can switch to other apps)."
~/pocketcompute/start.sh
