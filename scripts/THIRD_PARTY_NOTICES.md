# Third-Party Notices & Credits

## unlock-airtel-router

The Web UI backup/restore tooling (`scripts/zyxel_backup_restore.py`), SSH enable workflow (`scripts/01_enable_ssh.py`), and `X_5067F0_DebugVersionFlag` UI unlock method (`scripts/02_unlock_ui.py`) incorporate and adapt work from [`sanidhyy/unlock-airtel-router`](https://github.com/sanidhyy/unlock-airtel-router), licensed under the MIT License:

```text
MIT License

Copyright (c) 2026 Sanidhya Kumar Verma

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### Key Adaptation for Airtel Zyxel AOT-5221ZY (`R_2.11`)

On AOT-5221ZY firmware, `/cgi-bin/login_advance.cgi` hashes `MD5(password + ":" + sid)` without calling `encodeURIComponent(password)` when special characters are absent or handled differently. `scripts/zyxel_backup_restore.py` inspects the fetched login HTML and applies `encodeURIComponent`-style escaping only when `"encodeURIComponent" in login_page`.

### Additional Upstream Acknowledgments (noted in `unlock-airtel-router`)

- [ankurpandeyvns](https://gist.github.com/ankurpandeyvns/0f72eb73f5724f83b9ceebe079162505) — original Zyxel `romfile.cfg` AES-256-CBC decrypt/encrypt research.
- [r/Airtel](https://www.reddit.com/r/Airtel/comments/1v6c308/unlock_ssh/) — `X_5067F0_RemoteMGMT` / `UserLevel=0` LAN SSH unlock technique.
