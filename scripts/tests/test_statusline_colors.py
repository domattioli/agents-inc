from pathlib import Path
import subprocess
import unittest

SOURCE=(Path(__file__).parents[1]/'statusline.sh').read_text()

class ColorTests(unittest.TestCase):
    def test_google_family_names_share_existing_tier_colors(self):
        start=SOURCE.index('tier_color(){')
        end=SOURCE.index('# Name colors:',start)
        script='CT1=bright; CT2=upper; CT3=middle; CT4=dark; CT5=dull; CN=neutral;\n'+SOURCE[start:end]
        for google,peer in [('gemini-4-neon-medium','luna'),('gemini-4-carbon-low','terra'),('gemini-4-hydrogen-high','sol'),('argon-unavailable','astra')]:
            actual=subprocess.check_output(['bash','-c',script+'\ntier_color "$1"; printf "\\n"; tier_color "$2"','test',google,peer],text=True).splitlines()
            self.assertEqual(actual[0],actual[1])
    def test_pressure_ramp_endpoints_unchanged(self):
        start=SOURCE.index('ramp_c(){')
        end=SOURCE.index('# Names (models',start)
        script='CMODE=24;\n'+SOURCE[start:end]+'\nramp_c 0; printf "%s\\n" "$_c"; ramp_c 1000; printf "%s\\n" "$_c"'
        actual=subprocess.check_output(['bash','-c',script],text=True).splitlines()
        self.assertEqual(actual,['\033[38;2;0;224;255m','\033[38;2;255;102;214m'])
    def test_gemini_quota_uses_shared_bar_and_clock_functions(self):
        # Gemini rows pass QCD=1 (live countdown while the reset is ahead) and the 7D LOCK inputs before the shared quota vars.
        for name in ('QCD=1 QSTALE=$g5s QOBS=$g5o NW=$fnw tsum 12', 'QCD=1 QSTALE=$g7s QOBS=$g7o LBL="~" NW=$fnw csum 12'):
            self.assertIn(name,SOURCE)
        for fragment in ('$(qbar "$2" "$(hotlbl "$2" 5H)") $(qclock "$3" 18000)', '$(qbar "$3" "$(hotlbl "$3" 7D)") $(qclock "$4" 604800)'):
            self.assertIn(fragment,SOURCE)

    def test_cache_metric_values_change_with_data_unknown_stays_dim(self):
        palette=SOURCE[SOURCE.index('ramp_c(){'):SOURCE.index('# Names (models')]
        ramp=SOURCE[SOURCE.index('ramp_t(){'):SOURCE.index('# Presentation tier colors:')]
        metric=SOURCE[SOURCE.index('session_metric(){'):SOURCE.index('if [ "$native_session" != null ]; then\n row 1')]
        helpers='''
CMODE=24; CN=neutral; CD=dim; R=reset
pct(){ case "$1" in *[!0-9.]*|"") printf '—';; *) printf '%s' "$1";; esac; }
level(){ case "$1" in *[!0-9.]*|"") printf dim;; *) ramp_c "$((${1%.*}*10))"; printf '%s' "$_c";; esac; }
tok(){ printf '%s' "$1"; }
pad_left(){ printf '%4s' "$2"; }
'''
        # session_metric <label> <raw> <mode> <permille>: the caller passes the value and its colour position
        # (session_cache.py miss_permille: low hit = high miss = magenta; SPEC "Freehand layout" Colour).
        def output(raw,mode,permille=''):
            script=helpers+palette+ramp+metric+'\nsession_metric TEST "$1" "$2" "$3"'
            return subprocess.check_output(['bash','-c',script,'test',raw,mode,permille],text=True)
        import importlib.util
        spec=importlib.util.spec_from_file_location('sc',str(Path(__file__).parents[1]/'statusline.d'/'session_cache.py'))
        sc=importlib.util.module_from_spec(spec); spec.loader.exec_module(sc)
        self.assertIn('\033[38;2;0;224;255m',output('100','pct',str(sc.miss_permille(100))))
        self.assertIn('\033[38;2;255;102;214m',output('0','pct',str(sc.miss_permille(0))))
        self.assertIn('dim',output('','pct'))
        high=output('300000','tok','1000')
        low=output('300000','tok','0')
        self.assertIn('\033[38;2;255;102;214m',high)
        self.assertNotEqual(high,low)
