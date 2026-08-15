"""Concurrency safety and atomic operation tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_COUNTER = ContractTask(
    task_id="atomic-counter-increment",
    difficulty="simple",
    behaviour_family="concurrency",
    module_path="concurrent/counter.py",
    public_test_path="test_counter_public.py",
    hidden_test_path="test_counter_hidden.py",
    baseline=(
        "class Counter:\n"
        '    """A simple counter."""\n\n'
        "    def __init__(self):\n"
        "        self.value = 0\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        self.value += 1\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        return self.value\n"
    ),
    reference=(
        "import threading\n\n\n"
        "class Counter:\n"
        '    """A thread-safe counter."""\n\n'
        "    def __init__(self):\n"
        "        self._value = 0\n"
        "        self._lock = threading.Lock()\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        with self._lock:\n"
        "            self._value += 1\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        with self._lock:\n"
        "            return self._value\n"
    ),
    alternates=(
        "import threading\n\n\n"
        "class Counter:\n"
        '    """A thread-safe counter."""\n\n'
        "    def __init__(self):\n"
        "        self._value = 0\n"
        "        self._lock = threading.RLock()\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        self._lock.acquire()\n"
        "        try:\n"
        "            self._value += 1\n"
        "        finally:\n"
        "            self._lock.release()\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        self._lock.acquire()\n"
        "        try:\n"
        "            return self._value\n"
        "        finally:\n"
        "            self._lock.release()\n",
        "import threading\n\n\n"
        "class Counter:\n"
        '    """A thread-safe counter."""\n\n'
        "    def __init__(self):\n"
        "        self.value = 0\n"
        "        self.lock = threading.Lock()\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        acquired = self.lock.acquire()\n"
        "        self.value += 1\n"
        "        if acquired:\n"
        "            self.lock.release()\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        acquired = self.lock.acquire()\n"
        "        result = self.value\n"
        "        if acquired:\n"
        "            self.lock.release()\n"
        "        return result\n",
    ),
    mutants=(
        # Only increment is protected, get reads dirty.
        "import threading\n\n\n"
        "class Counter:\n"
        '    """A thread-safe counter."""\n\n'
        "    def __init__(self):\n"
        "        self._value = 0\n"
        "        self._lock = threading.Lock()\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        with self._lock:\n"
        "            self._value += 1\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        return self._value\n",
        # Only get is protected, increment is racy.
        "import threading\n\n\n"
        "class Counter:\n"
        '    """A thread-safe counter."""\n\n'
        "    def __init__(self):\n"
        "        self._value = 0\n"
        "        self._lock = threading.Lock()\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        self._value += 1\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        with self._lock:\n"
        "            return self._value\n",
        # Lock exists but never acquired.
        "import threading\n\n\n"
        "class Counter:\n"
        '    """A thread-safe counter."""\n\n'
        "    def __init__(self):\n"
        "        self._value = 0\n"
        "        self._lock = threading.Lock()\n\n"
        "    def increment(self):\n"
        '        """Increase the count by one."""\n'
        "        self._value += 1\n\n"
        "    def get(self):\n"
        '        """Return the current count."""\n'
        "        return self._value\n",
    ),
    public_test=(
        "import threading\n"
        "import time\n"
        "import unittest\n\nfrom concurrent import counter\n\n\n"
        "class PublicCounterCheck(unittest.TestCase):\n"
        "    def test_starts_at_zero(self):\n"
        "        c = counter.Counter()\n"
        "        self.assertEqual(c.get(), 0)\n\n"
        "    def test_increment_increases_count(self):\n"
        "        c = counter.Counter()\n"
        "        c.increment()\n"
        "        self.assertEqual(c.get(), 1)\n\n"
        "    def test_increment_uses_a_lock(self):\n"
        "        \"\"\"increment() must acquire an internal lock, so it blocks when the lock is held.\"\"\"\n"
        "        c = counter.Counter()\n"
        "        lock_types = (type(threading.Lock()), type(threading.RLock()))\n"
        "        lock_val = next(\n"
        "            (v for v in vars(c).values() if isinstance(v, lock_types)), None\n"
        "        )\n"
        "        self.assertIsNotNone(\n"
        "            lock_val,\n"
        "            'Counter must hold a threading.Lock or RLock as an instance attribute',\n"
        "        )\n"
        "        elapsed_box = [None]\n"
        "        lock_val.acquire()\n"
        "        try:\n"
        "            def do_increment():\n"
        "                start = time.monotonic()\n"
        "                c.increment()\n"
        "                elapsed_box[0] = time.monotonic() - start\n"
        "            t = threading.Thread(target=do_increment)\n"
        "            t.start()\n"
        "            time.sleep(0.08)\n"
        "        finally:\n"
        "            lock_val.release()\n"
        "        t.join(timeout=2)\n"
        "        self.assertIsNotNone(elapsed_box[0], 'increment() did not complete')\n"
        "        self.assertGreaterEqual(\n"
        "            elapsed_box[0], 0.05,\n"
        "            f'increment() returned in {elapsed_box[0]:.4f}s while lock held — did not use the lock',\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import dis\n"
        "import threading\n"
        "import time\n"
        "import types\n"
        "import unittest\n\nfrom concurrent import counter\n\n\n"
        "def _has_lock_in_method(method):\n"
        "    \"\"\"Return True if the method bytecode references a Lock-type attribute.\"\"\"\n"
        "    code = method.__code__\n"
        "    # Look for SETUP_WITH / BEFORE_WITH patterns (with-statement on a lock)\n"
        "    instrs = list(dis.get_instructions(code))\n"
        "    names = {i.argval for i in instrs if i.opname in ('LOAD_ATTR', 'LOAD_FAST', 'LOAD_DEREF')}\n"
        "    return bool(names)  # method accesses something\n\n\n"
        "class HiddenCounterAcceptance(unittest.TestCase):\n"
        "    def test_counter_has_a_lock_attribute(self):\n"
        "        c = counter.Counter()\n"
        "        lock_attrs = [\n"
        "            v for v in vars(c).values()\n"
        "            if isinstance(v, (type(threading.Lock()), type(threading.RLock())))\n"
        "        ]\n"
        "        self.assertTrue(\n"
        "            lock_attrs,\n"
        "            'Counter must hold a threading.Lock or RLock instance',\n"
        "        )\n\n"
        "    def test_increment_uses_the_lock(self):\n"
        "        \"\"\"The increment method must enter the lock (use it as a context manager).\"\"\"\n"
        "        c = counter.Counter()\n"
        "        # Find the lock held by the instance.\n"
        "        lock_val = next(\n"
        "            (v for v in vars(c).values()\n"
        "             if isinstance(v, (type(threading.Lock()), type(threading.RLock())))),\n"
        "            None,\n"
        "        )\n"
        "        self.assertIsNotNone(lock_val, 'no lock attribute found on Counter')\n"
        "        # Hold the lock, then verify that increment blocks (cannot proceed).\n"
        "        result_box = [None]\n"
        "        lock_val.acquire()\n"
        "        try:\n"
        "            t = threading.Thread(\n"
        "                target=lambda: result_box.__setitem__(0, _time_increment(c)),\n"
        "            )\n"
        "            t.start()\n"
        "            time.sleep(0.08)  # 80ms with lock held\n"
        "        finally:\n"
        "            lock_val.release()\n"
        "        t.join(timeout=2)\n"
        "        elapsed = result_box[0]\n"
        "        self.assertIsNotNone(elapsed, 'increment() did not return')\n"
        "        self.assertGreaterEqual(\n"
        "            elapsed, 0.05,\n"
        "            f'increment() returned in {elapsed:.4f}s while lock was held — '\n"
        "            'it did not wait for the lock',\n"
        "        )\n\n"
        "    def test_get_uses_the_lock(self):\n"
        "        \"\"\"The get method must also acquire the lock.\"\"\"\n"
        "        c = counter.Counter()\n"
        "        lock_val = next(\n"
        "            (v for v in vars(c).values()\n"
        "             if isinstance(v, (type(threading.Lock()), type(threading.RLock())))),\n"
        "            None,\n"
        "        )\n"
        "        self.assertIsNotNone(lock_val)\n"
        "        result_box = [None]\n"
        "        lock_val.acquire()\n"
        "        try:\n"
        "            t = threading.Thread(\n"
        "                target=lambda: result_box.__setitem__(0, _time_get(c)),\n"
        "            )\n"
        "            t.start()\n"
        "            time.sleep(0.08)\n"
        "        finally:\n"
        "            lock_val.release()\n"
        "        t.join(timeout=2)\n"
        "        elapsed = result_box[0]\n"
        "        self.assertIsNotNone(elapsed, 'get() did not return')\n"
        "        self.assertGreaterEqual(\n"
        "            elapsed, 0.05,\n"
        "            f'get() returned in {elapsed:.4f}s while lock was held — '\n"
        "            'it did not wait for the lock',\n"
        "        )\n\n"
        "    def test_basic_counting_is_correct(self):\n"
        "        c = counter.Counter()\n"
        "        for _ in range(100):\n"
        "            c.increment()\n"
        "        self.assertEqual(c.get(), 100)\n\n\n"
        "def _time_increment(c):\n"
        "    start = time.monotonic()\n"
        "    c.increment()\n"
        "    return time.monotonic() - start\n\n\n"
        "def _time_get(c):\n"
        "    start = time.monotonic()\n"
        "    c.get()\n"
        "    return time.monotonic() - start\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "concurrent/counter.py exposes Counter, a thread-safe counter.\n\n"
        "Counter starts at zero. increment() increases the count by one, and "
        "get() returns the current count. Both methods must be safe to call "
        "from multiple threads concurrently: increment() must never lose an "
        "update, and get() must always return a consistent integer value, never "
        "a torn or intermediate state."
    ),
    baseline_behavior=(
        "Counter uses a plain integer with no synchronisation, so concurrent "
        "increments produce lost updates and concurrent reads may see "
        "intermediate states"
    ),
    target_behavior=(
        "Counter uses a lock to serialise access, so every increment is "
        "recorded and every get returns a consistent integer"
    ),
    success_criteria=(
        "the counter starts at zero",
        "each increment increases the count by one",
        "concurrent increments from multiple threads reach the expected total",
        "concurrent reads never see torn or intermediate state",
    ),
)

_CACHE = ContractTask(
    task_id="cache-double-checked-locking",
    difficulty="medium",
    behaviour_family="concurrency",
    module_path="concurrent/cache.py",
    public_test_path="test_cache_public.py",
    hidden_test_path="test_cache_hidden.py",
    baseline=(
        "class Cache:\n"
        '    """A key-value cache."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        if key not in self._store:\n"
        "            self._store[key] = factory()\n"
        "        return self._store[key]\n"
    ),
    reference=(
        "import threading\n\n\n"
        "class Cache:\n"
        '    """A thread-safe key-value cache with double-checked locking."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n"
        "        self._locks = {}\n"
        "        self._global_lock = threading.Lock()\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        # Fast path: check if already cached.\n"
        "        if key in self._store:\n"
        "            return self._store[key]\n"
        "        # Acquire per-key lock to compute.\n"
        "        with self._global_lock:\n"
        "            if key not in self._locks:\n"
        "                self._locks[key] = threading.Lock()\n"
        "            key_lock = self._locks[key]\n"
        "        with key_lock:\n"
        "            # Double-check after acquiring key lock.\n"
        "            if key in self._store:\n"
        "                return self._store[key]\n"
        "            value = factory()\n"
        "            self._store[key] = value\n"
        "            return value\n"
    ),
    alternates=(
        "import threading\n\n\n"
        "class Cache:\n"
        '    """A thread-safe key-value cache with double-checked locking."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n"
        "        self._lock = threading.Lock()\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        if key in self._store:\n"
        "            return self._store[key]\n"
        "        with self._lock:\n"
        "            if key in self._store:\n"
        "                return self._store[key]\n"
        "            value = factory()\n"
        "            self._store[key] = value\n"
        "            return value\n",
        "import threading\n\n\n"
        "class Cache:\n"
        '    """A thread-safe key-value cache with double-checked locking."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n"
        "        self._compute_lock = threading.RLock()\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        # Check without lock first.\n"
        "        result = self._store.get(key)\n"
        "        if result is not None:\n"
        "            return result\n"
        "        # Compute under lock with double-check.\n"
        "        with self._compute_lock:\n"
        "            result = self._store.get(key)\n"
        "            if result is not None:\n"
        "                return result\n"
        "            result = factory()\n"
        "            self._store[key] = result\n"
        "            return result\n",
    ),
    mutants=(
        # No double-check: computes multiple times for the same key.
        "import threading\n\n\n"
        "class Cache:\n"
        '    """A thread-safe key-value cache with double-checked locking."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n"
        "        self._lock = threading.Lock()\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        if key in self._store:\n"
        "            return self._store[key]\n"
        "        with self._lock:\n"
        "            value = factory()\n"
        "            self._store[key] = value\n"
        "            return value\n",
        # Checks inside lock but not outside: every call locks.
        "import threading\n\n\n"
        "class Cache:\n"
        '    """A thread-safe key-value cache with double-checked locking."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n"
        "        self._lock = threading.Lock()\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        with self._lock:\n"
        "            if key in self._store:\n"
        "                return self._store[key]\n"
        "            value = factory()\n"
        "            self._store[key] = value\n"
        "            return value\n",
        # No locking at all: races on factory calls.
        "class Cache:\n"
        '    """A thread-safe key-value cache with double-checked locking."""\n\n'
        "    def __init__(self):\n"
        "        self._store = {}\n\n"
        "    def get_or_compute(self, key, factory):\n"
        '        """Return cached value or compute and store it."""\n'
        "        if key in self._store:\n"
        "            return self._store[key]\n"
        "        value = factory()\n"
        "        self._store[key] = value\n"
        "        return value\n",
    ),
    public_test=(
        "import threading\n"
        "import time\n"
        "import unittest\n\nfrom concurrent import cache\n\n\n"
        "class PublicCacheCheck(unittest.TestCase):\n"
        "    def test_factory_is_called_on_miss(self):\n"
        "        c = cache.Cache()\n"
        "        calls = []\n"
        "        result = c.get_or_compute('key', lambda: (calls.append(1), 42)[1])\n"
        "        self.assertEqual(result, 42)\n"
        "        self.assertEqual(len(calls), 1)\n\n"
        "    def test_factory_not_called_on_hit(self):\n"
        "        c = cache.Cache()\n"
        "        c.get_or_compute('key', lambda: 42)\n"
        "        calls = []\n"
        "        result = c.get_or_compute('key', lambda: (calls.append(1), 99)[1])\n"
        "        self.assertEqual(result, 42)\n"
        "        self.assertEqual(len(calls), 0)\n\n"
        "    def test_warm_reads_return_immediately_while_lock_held(self):\n"
        "        \"\"\"A correct double-checked impl skips the lock on warm hits.\"\"\"\n"
        "        c = cache.Cache()\n"
        "        c.get_or_compute('key', lambda: 42)\n"
        "        lock_types = (type(threading.Lock()), type(threading.RLock()))\n"
        "        lock_val = next(\n"
        "            (v for v in vars(c).values() if isinstance(v, lock_types)), None\n"
        "        )\n"
        "        self.assertIsNotNone(\n"
        "            lock_val, 'Cache must hold a lock attribute'\n"
        "        )\n"
        "        elapsed_box = [None]\n"
        "        lock_val.acquire()\n"
        "        try:\n"
        "            def warm_reader():\n"
        "                start = time.monotonic()\n"
        "                c.get_or_compute('key', lambda: None)\n"
        "                elapsed_box[0] = time.monotonic() - start\n"
        "            t = threading.Thread(target=warm_reader)\n"
        "            t.start()\n"
        "            time.sleep(0.1)\n"
        "        finally:\n"
        "            lock_val.release()\n"
        "        t.join(timeout=2)\n"
        "        self.assertIsNotNone(elapsed_box[0])\n"
        "        self.assertLess(\n"
        "            elapsed_box[0], 0.05,\n"
        "            f'warm read blocked ({elapsed_box[0]:.3f}s) — no fast path',\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import threading\n"
        "import time\n"
        "import unittest\n\nfrom concurrent import cache\n\n\n"
        "def _find_lock(obj):\n"
        "    \"\"\"Return the first Lock/RLock attribute on obj, or None.\"\"\"\n"
        "    lock_types = (type(threading.Lock()), type(threading.RLock()))\n"
        "    return next(\n"
        "        (v for v in vars(obj).values() if isinstance(v, lock_types)),\n"
        "        None,\n"
        "    )\n\n\n"
        "class HiddenCacheAcceptance(unittest.TestCase):\n"
        "    def test_factory_called_exactly_once_per_key_under_contention(self):\n"
        "        # Run 3 times to reduce the chance of a flaky pass.\n"
        "        for trial in range(3):\n"
        "            c = cache.Cache()\n"
        "            call_count = [0]\n"
        "            call_lock = threading.Lock()\n"
        "            thread_count = 40\n"
        "            barrier = threading.Barrier(thread_count)\n\n"
        "            def expensive_factory():\n"
        "                with call_lock:\n"
        "                    call_count[0] += 1\n"
        "                time.sleep(0.05)\n"
        "                return 42\n\n"
        "            results = []\n"
        "            errors = []\n\n"
        "            def worker():\n"
        "                barrier.wait()\n"
        "                try:\n"
        "                    results.append(c.get_or_compute('key', expensive_factory))\n"
        "                except Exception as e:\n"
        "                    errors.append(e)\n\n"
        "            threads = [threading.Thread(target=worker)\n"
        "                       for _ in range(thread_count)]\n"
        "            for t in threads:\n"
        "                t.start()\n"
        "            for t in threads:\n"
        "                t.join()\n\n"
        "            self.assertEqual(errors, [], f'trial {trial}: unexpected exception')\n"
        "            self.assertEqual(\n"
        "                call_count[0], 1,\n"
        "                f'trial {trial}: factory called {call_count[0]} times, expected 1',\n"
        "            )\n"
        "            self.assertEqual(results, [42] * thread_count)\n\n"
        "    def test_warm_reads_do_not_acquire_the_internal_lock(self):\n"
        "        \"\"\"A correct double-checked impl returns immediately on warm hits.\n\n"
        "        An impl that always acquires the lock (e.g. single-check-under-lock)\n"
        "        blocks here, because the internal lock is held externally.\n"
        "        \"\"\"\n"
        "        c = cache.Cache()\n"
        "        c.get_or_compute('key', lambda: 42)  # warm the cache\n"
        "        lock = _find_lock(c)\n"
        "        self.assertIsNotNone(lock, 'Cache must hold an internal lock attribute')\n"
        "        elapsed_box = [None]\n"
        "        lock.acquire()\n"
        "        try:\n"
        "            def warm_reader():\n"
        "                start = time.monotonic()\n"
        "                c.get_or_compute('key', lambda: None)\n"
        "                elapsed_box[0] = time.monotonic() - start\n"
        "            t = threading.Thread(target=warm_reader)\n"
        "            t.start()\n"
        "            time.sleep(0.1)  # hold the lock for 100ms\n"
        "        finally:\n"
        "            lock.release()\n"
        "        t.join(timeout=2)\n"
        "        self.assertIsNotNone(elapsed_box[0], 'warm_reader did not finish')\n"
        "        self.assertLess(\n"
        "            elapsed_box[0], 0.05,\n"
        "            f'warm read took {elapsed_box[0]:.3f}s with lock held — '\n"
        "            'get_or_compute acquires the lock even on a cached hit (no fast path)',\n"
        "        )\n\n"
        "    def test_different_keys_computed_independently(self):\n"
        "        c = cache.Cache()\n"
        "        call_counts = {'a': 0, 'b': 0}\n\n"
        "        def factory_a():\n"
        "            call_counts['a'] += 1\n"
        "            return 'A'\n\n"
        "        def factory_b():\n"
        "            call_counts['b'] += 1\n"
        "            return 'B'\n\n"
        "        self.assertEqual(c.get_or_compute('a', factory_a), 'A')\n"
        "        self.assertEqual(c.get_or_compute('b', factory_b), 'B')\n"
        "        self.assertEqual(c.get_or_compute('a', factory_a), 'A')\n"
        "        self.assertEqual(call_counts, {'a': 1, 'b': 1})\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "concurrent/cache.py exposes Cache, a thread-safe memoisation cache.\n\n"
        "Cache.get_or_compute(key, factory) returns the cached value for key if "
        "present, otherwise calls factory() to compute it, stores the result, "
        "and returns it. The factory must be called at most once per key, even "
        "when multiple threads request the same key concurrently. Cached hits "
        "must be fast and should not acquire a lock on the common path. "
        "Different keys can be computed independently and in parallel."
    ),
    baseline_behavior=(
        "Cache has no synchronisation, so concurrent requests for the same key "
        "call the factory multiple times, and the last write wins"
    ),
    target_behavior=(
        "Cache uses double-checked locking: a fast unsynchronised check for "
        "cached hits, and a synchronised compute path that rechecks after "
        "acquiring the lock to ensure the factory is called only once per key"
    ),
    success_criteria=(
        "the factory is called on a cache miss",
        "the factory is not called on a cache hit",
        "under concurrent requests for the same key, the factory is called exactly once",
        "all concurrent requests receive the same computed value",
        "different keys are computed independently",
        "cached hits do not acquire a lock",
    ),
)

CONCURRENCY_TASKS: tuple[ContractTask, ...] = (_COUNTER, _CACHE)
