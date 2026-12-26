# [aio_executor] for the tests whose reactor has no time of its own: what a
# module gives to its thread runs at once.  (sdcard_thread_test.py runs the
# real one.)
#
# This file may be distributed under the terms of the GNU GPLv3 license.
import os, sys
REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
if os.path.join(REPO_DIR, "klippy") not in sys.path:
    sys.path.insert(0, os.path.join(REPO_DIR, "klippy"))
from extras import aio_executor

class InlineExecutor:
    def submit(self, func, *args, **kwargs):
        return func(*args, **kwargs)
    def wrap_obj(self, obj):
        return aio_executor.WrapperAIO(self, obj)

class InlineDispatcher:
    def allocate_executor(self, name=""):
        return InlineExecutor()
