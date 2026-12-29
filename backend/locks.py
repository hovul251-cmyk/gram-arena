from __future__ import annotations

import threading

# Единая блокировка операций с балансом внутри процесса.
# На PostgreSQL дополнительно используются SELECT ... FOR UPDATE.
WRITE_LOCK = threading.RLock()
