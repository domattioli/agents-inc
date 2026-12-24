"""Runs one test module with every skipIf(os.name == "nt") removed, to see which skipped tests really need Unix."""
import os, sys, unittest
real = unittest.skipIf
UN = []
def skipIf(cond, reason):
    if cond and os.name == "nt":
        def deco(f):
            f.__unskipped__ = reason
            return f
        return deco
    return real(cond, reason)
unittest.skipIf = skipIf
class R(unittest.TextTestResult):
    def _r(self, t):
        m = getattr(t, "_testMethodName", ""); f = getattr(t, m, None)
        return getattr(f, "__unskipped__", None) or getattr(type(t), "__unskipped__", None)
    def startTest(self, t):
        super().startTest(t); self.sub = False
    def rec(self, t, res, why=""):
        r = self._r(t)
        if r: print(f"\n@@{res}\t{t.id()}\t{r}\t{why}", flush=True)
    def addSuccess(self, t): super().addSuccess(t); (self.rec(t, "SUB" if self.sub else "PASS"))
    def addFailure(self, t, e): super().addFailure(t, e); self.rec(t, "FAIL", repr(e[1])[:300].replace("\n", " "))
    def addError(self, t, e): super().addError(t, e); self.rec(t, "ERROR", repr(e[1])[:300].replace("\n", " "))
    def addSkip(self, t, w): super().addSkip(t, w); self.rec(t, "SKIP", w)
    def addSubTest(self, t, s, e):
        super().addSubTest(t, s, e)
        if e: self.sub = True; self.rec(t, "SUBFAIL", repr(e[1])[:300].replace("\n", " "))
suite = unittest.defaultTestLoader.discover(sys.argv[1], pattern=sys.argv[2])
r = unittest.TextTestRunner(resultclass=R, verbosity=0).run(suite)
sys.exit(not r.wasSuccessful())
