"""usage: shard.py startdir module i k  -- run every k-th test (offset i) of one module, in this process."""
import sys, unittest
def flat(s):
    for t in s:
        if isinstance(t, unittest.TestSuite): yield from flat(t)
        else: yield t
if __name__ == '__main__':
    sd, mod, i, k = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
    tests = list(flat(unittest.TestLoader().discover(sd, pattern=mod + ".py")))
    mine = tests[i::k]
    big = [t for t in tests if t.id().endswith("BlockSizeTest.test_heading_plus_at_most_five_lines_under_every_valid_setting")]
    if big:  # one 135 s test over a grid: every shard checks its own i-th slice, together all combinations
        import itertools, types
        m = sys.modules[type(big[0]).__module__]
        m.itertools = types.SimpleNamespace(product=lambda *g: itertools.islice(itertools.product(*g), i, None, k))
        mine = [t for t in mine if t not in big] + big
    r = unittest.TextTestRunner(verbosity=1).run(unittest.TestSuite(mine))
    sys.exit(0 if r.wasSuccessful() else 1)
