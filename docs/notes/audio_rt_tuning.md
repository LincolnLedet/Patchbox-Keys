---
name: project_audio_rt_tuning
description: RT audio tuning applied 2026-07-05 to eliminate xrun static in Pianoteq grand piano
metadata: 
  node_type: memory
  type: project
  originSessionId: d29f4b54-7259-4800-ac37-a397074c096d
---

Xrun static when playing grand piano was caused by SD card write latency spiking kernel IRQ handling into JACK deadlines.

**Root causes found and fixed:**
1. **MODEP services** (modep-mod-host etc.) were consuming ~88% CPU from a rogue JACK client — stopped and disabled
2. **journald** was writing to SD card, causing periodic IRQ latency spikes → xruns every 2–3s. Fixed with `Storage=volatile` in `/etc/systemd/journald.conf.d/99-audio-rt.conf`
3. **VM dirty page flush** every 5s causing SD write storms. Fixed with `vm.dirty_writeback_centisecs=3000` in `/etc/sysctl.d/99-audio-rt.conf`
4. **padmap connection watcher** was calling 26 blind `jack_connect`/`jack_disconnect` every 15s, grabbing JACK graph lock → xrun cascade. Fixed to check first, call only when missing, interval 60s
5. **jalv** (setBfree) was running `SCHED_OTHER` — now started with `chrt --rr 79` in setbfree.service
6. **Pianoteq voices** reduced from 24 to 16, voices_thresh from 70 to 55

**Why:** SD card write latency on Pi with non-RT kernel causes periodic IRQ preemption of audio threads. journald writes to disk every few seconds were the trigger.

**How to apply:** If xruns return, check: `journalctl -u jack.service | grep xrun` for frequency. If every 2–3s at idle, SD write pressure is likely back — check `cat /etc/sysctl.d/99-audio-rt.conf` and `cat /etc/systemd/journald.conf.d/99-audio-rt.conf`. Also verify MODEP isn't running: `systemctl is-active modep-mod-host`.
