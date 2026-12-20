from pathlib import Path
import subprocess
import unittest

SOURCE=(Path(__file__).parents[1]/'statusline.sh').read_text()

class ColorTests(unittest.TestCase):
    def test_model_names_take_their_color_tier(self):
        start=SOURCE.index('tier_color(){')
        end=SOURCE.index('# Name colors:',start)
        script='CT1=1; CT2=2; CT3=3; CT4=4; CT5=5; CT6=6; CN=0;\n'+SOURCE[start:end]+'\nfor n in "$@"; do tier_color "$n"; printf "\\n"; done'
        table={'1':['gemini-4-carbon-low','GPT-6.3 Astra','Fable 5.1'],'2':['gemini-4-neon-medium','claude-opus-5-5-low','Opus 5.5'],
               '3':['gemini-4-argon-low','GPT-6.2 Sol','Sonnet 5.5'],'4':['GPT-6.1 Terra'],
               '5':['gemini-helium-high','GPT-6 Luna','Haiku 4.5'],'6':['gemini-4-hydrogen-high'],'0':['some-model']}
        names=[n for group in table.values() for n in group]
        actual=subprocess.check_output(['bash','-c',script,'test',*names],text=True).splitlines()
        self.assertEqual(dict(zip(names,actual)),{n:tier for tier,group in table.items() for n in group})
        others={'gemini-3.8-flash-lite':'5','gemini-3.8-flash':'4','mistral-large-latest':'1','upstage/solar-pro-3':'2','deepseek-chat':'3'}
        actual=subprocess.check_output(['bash','-c',script,'test',*others],text=True).splitlines()
        self.assertEqual(dict(zip(others,actual)),others)

    def test_tier_brightness_falls_strictly_in_both_color_modes(self):
        start=SOURCE.index('teal_color(){')
        end=SOURCE.index('# Colour rules',start)
        def lightness(rgb):
            lin=[(c/255/12.92) if c/255<=0.04045 else ((c/255+0.055)/1.055)**2.4 for c in rgb]
            return 0.2126*lin[0]+0.7152*lin[1]+0.0722*lin[2]
        cube=(0,95,135,175,215,255)
        for mode in ('24','256'):
            script=('CMODE=%s; fg(){ printf "%%s;%%s;%%s" "$1" "$2" "$3"; }\n' % mode)+SOURCE[start:end]+'\nprintf "%s\\n" "$CT1" "$CT2" "$CT3" "$CT4" "$CT5" "$CT6"'
            out=subprocess.check_output(['bash','-c',script],text=True).splitlines()
            if mode=='256':
                index=[int(v[len('\033[38;5;'):-1])-16 for v in out]
                rgb=[(cube[i//36],cube[i//6%6],cube[i%6]) for i in index]
            else:
                rgb=[tuple(int(p) for p in v.split(';')) for v in out]
            values=[lightness(c) for c in rgb]
            self.assertEqual(len(values),6)
            self.assertTrue(all(a>b for a,b in zip(values,values[1:])),(mode,rgb,values))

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
