"""F2: deny agents-inc dispatch wrapped in a compound Bash command; fail open on errors."""
import contextlib, io, json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import hook
from agents_inc.install.paths import InstallPaths

REASON = ("agents-inc must be the whole Bash call. Write the slots file in one call, dispatch in the next. "
          "Never set dangerouslyDisableSandbox.")


def bash(command):
    return {"session_id": "s1", "tool_name": "Bash", "tool_input": {"command": command}}


class CompoundDispatchTest(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"AGENTS_INC_AGENT_GATE": "advisory"}); env.start(); self.addCleanup(env.stop)
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.paths = InstallPaths.for_home(Path(self.tmp.name))

    def _run(self, payload):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            hook.run(self.paths, "agent-nudge", "claude", stdin=io.StringIO(json.dumps(payload)))
        return out.getvalue()

    def _assert_denied(self, command):
        data = json.loads(self._run(bash(command)))["hookSpecificOutput"]
        self.assertEqual(data["permissionDecision"], "deny")
        self.assertTrue(data["permissionDecisionReason"].startswith(REASON))

    def test_plain_dispatch_allowed(self):
        out = self._run(bash("agents-inc dispatch --model haiku slots.json"))
        self.assertNotIn("deny", out)

    def test_assignment_after_a_keyword_is_not_the_command_word(self):
        for command in ('for r in DomI agents-inc; do p=$(dirname "$r"); echo "$p"; done',
                        "if true; then d=$(dirname agents-inc); ls; fi", "{ x=$(pwd); echo agents-inc; }"):
            self.assertNotIn("deny", self._run(bash(command)), command)

    def test_a_script_string_that_expands_but_never_names_the_launcher_is_allowed(self):
        for command in ("bash -c '$CMD --version'", "sh -c \"$(cat build.sh)\"", "bash -c 'source .venv/bin/activate; pytest'"):
            self.assertNotIn("deny", self._run(bash(command)), command)

    def test_a_script_string_that_expands_and_names_the_launcher_is_denied(self):
        for command in ("A=agents-inc bash -c '$A dispatch s.json'", "bash -c 'x=agents-inc; $x run s.json'"):
            self._assert_denied(command)

    def test_launcher_behind_a_keyword_and_an_assignment_is_denied(self):
        for command in ("A=agents-inc; if true; then X=1 $A dispatch s.json; fi",
                        "for i in 1; do X=1 agents-inc dispatch s.json; done",
                        "{ X=1 $(which agents-inc) dispatch s.json; }"):
            self._assert_denied(command)

    def test_spec051_read_only_and_data(self):
        for command in ("agents-inc dispatch --help | head", "agents-inc run -h > out", "agents-inc dispatch --rules; echo ok",
                        "rg 'agents-inc dispatch' $DIR | sort", "echo $(grep 'agents-inc dispatch' file)",
                        "for x in a b; do grep 'agents-inc dispatch' $x; done",
                        "cat <<EOF\nagents-inc dispatch\nEOF", "grep $'agents-inc dispatch' file",
                        "git log --grep='agents-inc dispatch'", "gh issue list --search 'agents-inc dispatch'",
                        "agents-inc run --model x < slots.json"):
            with self.subTest(command=command): self._assert_allowed(command)

    def test_spec051_violations_remain_denied(self):
        for command in ("agents-inc dispatch --help --slots x | cat", "agents-inc run --model x < $F",
                        "agents-inc dispatch x | cat", "agents-inc dispatch x; echo x", "cd /tmp && agents-inc run x",
                        "agents-inc luna x 2>&1", "echo $(agents-inc dispatch x)",
                        "cat <<EOF | bash\nagents-inc dispatch\nEOF", "sh -c 'agents-inc dispatch'",
                        "env agents-inc dispatch", "find . -exec agents-inc dispatch {} ;",
                        "'grep' 'agents-inc dispatch'", "$X 'agents-inc dispatch'",
                        "$'\\x61gents-inc' dispatch", "agents-inc $'dispatch'",
                        "git -c alias.x='!agents-inc dispatch' x", "gh alias set x 'agents-inc dispatch'",
                        "python -c 'agents-inc dispatch'", "grep x > $'agents-inc dispatch'"):
            with self.subTest(command=command): self._assert_denied(command)

    def test_data_commands_cannot_execute_program_arguments(self):
        for command in ("rg --pre='agents-inc dispatch' x .", "sort --compress-program=agents-inc x; echo agents-inc dispatch",
                        "git grep -O'agents-inc dispatch' x", "git grep --open-files-in-pager='agents-inc run' x",
                        "rg --hostname-bin 'agents-inc dispatch' x", "git diff --ext-diff 'agents-inc dispatch'",
                        "git diff --textconv 'agents-inc dispatch'", "rg --exec 'agents-inc dispatch' x"):
            with self.subTest(command=command): self._assert_denied(command)
        command = "sort --compress-program=agents-inc x"
        self.assertFalse(hook._data_only(hook._parse(command, 0, "")[0], command))

    def test_cd_and_dispatch_denied(self):
        self._assert_denied("cd /x && agents-inc dispatch --model haiku slots.json")

    def test_heredoc_then_dispatch_denied(self):
        self._assert_denied("cat > s.json <<EOF\n{}\nEOF\nagents-inc dispatch --model haiku s.json")

    def test_pipe_denied(self):
        self._assert_denied("agents-inc dispatch --model haiku s.json | tail -5")

    def test_run_and_luna_denied(self):
        self._assert_denied("agents-inc run s.json; echo done")
        self._assert_denied("agents-inc luna x > out.txt")

    def test_unrelated_compound_allowed(self):
        self.assertEqual(hook.compound_deny(bash("cd /x && ls | tail")), "")

    def _assert_allowed(self, command):
        self.assertEqual(hook.compound_deny(bash(command)), "")

    def test_quoted_marker_allowed(self):
        self._assert_denied('git commit -m "agents-inc dispatch; x"')  # minimal allowlist ruling 2026-11-16
        self._assert_denied('git commit -m "fix agents-inc dispatch; tidy"')  # minimal allowlist ruling 2026-11-16

    def test_quoted_redirect_arg_allowed(self):
        self._assert_allowed("agents-inc dispatch --slots s.json --message 'a > b'")

    def test_env_prefix_denied(self):
        self._assert_denied("AGENTS_INC_ALLOW_SANDBOXED=1 agents-inc dispatch --model haiku s.json")

    def test_double_quoted_subst_denied(self):
        self._assert_denied('agents-inc dispatch --message "$(cat x)" s.json')

    def test_single_quoted_subst_allowed(self):
        self._assert_allowed("agents-inc dispatch --message '$(x)' s.json")

    def test_unbalanced_quote_falls_back(self):
        self._assert_denied("agents-inc dispatch --message 'oops; s.json")

    def test_newline_separated_denied(self):
        self._assert_denied("ls\nagents-inc dispatch --model haiku s.json")

    def test_absolute_path_launcher_denied(self):
        self._assert_denied("/Users/x/.local/bin/agents-inc dispatch --model haiku s.json && ls")

    def test_echo_mention_allowed(self):
        self._assert_allowed("echo agents-inc dispatch")

    def test_hash_in_word_does_not_hide_chain(self):
        self._assert_denied("agents-inc dispatch --slots s.json --tag a#b && rm -rf x")

    def test_hash_comment_then_newline_command_denied(self):
        self._assert_denied("agents-inc dispatch s.json # note\nrm -rf x")

    def test_dispatch_in_double_quoted_subst_denied(self):
        self._assert_denied('echo "$(agents-inc dispatch s.json)"')

    def test_dispatch_in_backtick_subst_denied(self):
        self._assert_denied("echo `agents-inc dispatch s.json`")

    def test_dispatch_in_shell_c_denied(self):
        self._assert_denied('bash -c "agents-inc dispatch s.json"')
        self._assert_denied("sh -c 'agents-inc dispatch s.json'")

    def test_wrapper_words_denied(self):
        for wrapper in ("env", "exec", "command", "nohup", "time", "nice", "xargs"):
            self._assert_denied(f"{wrapper} agents-inc dispatch --slots s.json")

    def test_leading_backslash_denied(self):
        self._assert_denied("\\agents-inc dispatch s.json && ls")

    def test_echo_quoted_prose_still_allowed(self):
        self._assert_allowed('echo "run agents-inc dispatch later"')

    def test_equals_flag_with_quoted_semicolon_allowed(self):
        self._assert_allowed('agents-inc dispatch --message="a;b" --slots s.json')

    def test_reason_names_plain_form(self):
        data = json.loads(hook.compound_deny(bash("agents-inc dispatch s.json && ls")))["hookSpecificOutput"]
        reason = data["permissionDecisionReason"]
        self.assertTrue(reason.startswith(REASON))
        self.assertIn("Run it as: agents-inc dispatch --slots <file> --model <alias>", reason)
        self.assertIn("found: &&", reason)

    def test_brace_and_keyword_heads_denied(self):
        self._assert_denied("{ agents-inc dispatch s.json; printf done; }")
        self._assert_denied("if true; then agents-inc dispatch s.json; printf done; fi")

    def test_eval_and_quoted_launcher_shell_c_denied(self):
        self._assert_denied("eval 'agents-inc dispatch s.json; printf done'")
        self._assert_denied("bash -c \"'agents-inc' dispatch s.json; printf done\"")

    def test_launcher_expansion_denied(self):
        self._assert_denied('launcher=agents-inc; "$launcher" dispatch s.json; printf done')
        self._assert_denied("agents-${EMPTY-}inc dispatch s.json; printf done")
        self._assert_denied("$'agents-inc' dispatch s.json; printf done")
        self._assert_denied("agents-\\\ninc dispatch s.json; printf done")

    def test_quoted_launcher_in_substitution_denied(self):
        self._assert_denied("""printf '%s' "$('agents-inc' dispatch s.json; printf done)\"""")

    def test_premature_close_denied(self):
        self._assert_denied("""printf '%s' "$(printf ')'; agents-inc dispatch s.json)\"""")

    def test_alias_denied(self):
        self._assert_denied("shopt -s expand_aliases\nalias ai='agents-inc'\nai dispatch s.json; printf done")

    def test_hiding_shapes_allowed_without_agents_inc(self):
        self._assert_allowed("ls $HOME")
        self._assert_allowed("if true; then ls; fi")
        self._assert_allowed("eval \"$(ssh-agent)\"")
        self._assert_allowed("{ ls; }")

    def test_quoted_operator_argument_allowed(self):
        self._assert_allowed("agents-inc dispatch s.json --message '&&'")
        self._assert_allowed("agents-inc dispatch s.json --message '&''&'")
        self._assert_allowed('agents-inc dispatch s.json --message "&&"')
        self._assert_allowed("agents-inc dispatch s.json --message=x'&&'")

    def test_quoted_operator_does_not_hide_real_one(self):
        self._assert_denied("agents-inc dispatch s.json --message '&&' && ls")

    def test_quoted_heredoc_body_allowed(self):
        self._assert_allowed("cat <<'EOF'\nagents-inc dispatch s.json\nEOF")
        self._assert_allowed("cat <<'EOF'\nagents-inc dispatch s.json && ls; echo $(x)\n\nEOF")
        self._assert_allowed("cat <<-EOF\n\tagents-inc dispatch s.json; ls\n\tEOF")

    def test_heredoc_then_real_dispatch_denied(self):
        self._assert_denied("cat <<'EOF'\nprose\nEOF\nagents-inc dispatch s.json")

    def test_unquoted_heredoc_substitution_denied(self):
        self._assert_denied("cat <<EOF\n$(agents-inc dispatch s.json)\nEOF")

    def test_quoted_prose_in_substitution_allowed(self):
        self._assert_allowed("""printf '%s' "$(printf '%s' 'agents-inc dispatch s.json')\"""")

    def test_comment_substitution_allowed(self):
        self._assert_allowed("printf done # $(agents-inc dispatch s.json)")

    def test_wrapper_running_other_command_allowed(self):
        self._assert_denied("env printf '%s' agents-inc dispatch")  # allowlist ruling 2026-11-16
        self._assert_denied("env -i FOO=1 printf agents-inc dispatch")  # allowlist ruling 2026-11-16
        self._assert_denied("env -u X FOO=1 agents-inc dispatch s.json")

    def test_quoted_assignment_is_command_name(self):
        self._assert_denied("'X=1' agents-inc dispatch s.json")  # allowlist ruling 2026-11-16

    def test_quoted_paren_in_substitution_is_data(self):
        self._assert_allowed("""printf '%s' "$(printf ')' )\"""")
        self._assert_denied("""printf '%s' "$(printf ')'; agents-inc dispatch s.json)\"""")

    def test_reason_names_element_for_premature_close(self):
        data = json.loads(hook.compound_deny(bash("""printf '%s' "$(printf ')'; agents-inc dispatch s.json)\"""")))
        self.assertIn("found: command substitution", data["hookSpecificOutput"]["permissionDecisionReason"])

    def test_exception_fails_open(self):
        with mock.patch.object(hook, "_tool_input", side_effect=RuntimeError("boom")):
            self.assertEqual(hook.compound_deny(bash("cd x && agents-inc dispatch s")), "")

    # #152 F1-F4: a literal mention after for/if/eval/bash -c is allowed; an executed dispatch there is denied.
    def test_f1_for_literal_allowed_executable_denied(self):
        self._assert_allowed('for w in agents-inc dispatch; do echo "$w"; done')
        self._assert_denied("for w in a; do agents-inc dispatch s.json; done")
        self._assert_denied("for w in agents-inc; do $w dispatch s.json; done")

    def test_f2_if_literal_allowed_executable_denied(self):
        self._assert_allowed("if grep -q 'agents-inc dispatch' notes.md; then echo yes; fi")
        self._assert_denied("if true; then agents-inc dispatch s.json; printf done; fi")
        self._assert_denied("while true; do agents-inc run s.json; done")

    def test_f3_eval_literal_allowed_executable_denied(self):
        self._assert_denied("eval \"echo 'agents-inc dispatch'\"")  # allowlist ruling 2026-11-16
        self._assert_denied("eval 'agents-inc dispatch s.json; printf done'")
        self._assert_denied("eval 'agents-inc dispatch s.json'")
        self._assert_denied('eval "$cmd" agents-inc')

    def test_f4_shell_c_literal_allowed_executable_denied(self):
        self._assert_denied('bash -c "grep \'agents-inc dispatch\' log.txt"')  # allowlist ruling 2026-11-16
        self._assert_denied('bash -c "agents-inc dispatch s.json"')
        self._assert_denied('bash -c "echo hi; agents-inc dispatch s.json"')
        self._assert_denied("sh -c 'agents-inc luna x'")

    def test_opaque_heads_still_fail_closed(self):
        self._assert_denied("source env.sh; agents-inc dispatch s.json")

    # #152 B7, B8 and the 2026-11-11 false deny: redirection operands are files, not command words.
    def test_redirect_target_under_agents_inc_path_allowed(self):
        self._assert_allowed("D=/Users/x/Projects/agents-inc/.scratch/issues; gh issue list --json number > $D/open.json")
        self._assert_allowed("gh issue list > /Users/x/Projects/agents-inc/.scratch/open.json 2>&1")

    def test_grep_pattern_with_launcher_words_allowed(self):
        self._assert_allowed('grep -rn "agents-inc doctor" docs/ > $OUT/hits.txt')
        self._assert_allowed("grep -c 'agents-inc doctor' README.md 2>/dev/null | head -1")

    def test_cwd_path_mention_with_expanded_head_allowed(self):
        self._assert_allowed("cd /Users/x/Projects/agents-inc/tools && $PY demo.py")
        self._assert_denied("X=agents-inc; $X dispatch s.json")
        self._assert_denied("X=/Users/x/.local/bin/agents-inc; cd /tmp && $X dispatch s.json")

    def test_redirect_before_or_inside_dispatch_denied(self):
        self._assert_denied(">out agents-inc dispatch s.json")
        self._assert_denied("agents-inc >out dispatch s.json")
        self._assert_denied("2>err agents-inc dispatch s.json")
        self._assert_denied("agents-inc dispatch s.json > out.txt")

    def test_redirect_target_does_not_swallow_next_command(self):
        self._assert_denied("printf x >\nagents-inc dispatch s.json".replace("\\n", "\n"))
        self._assert_denied("cat <<EOF > out\nbody\nEOF\nagents-inc dispatch s.json")

    def test_blank_and_comment_lines_around_the_launcher_are_not_compound(self):
        run = "agents-inc dispatch --slots s.json --model haiku"
        for command in (run + "\n", "\n" + run, run + "\n\n  \n", "# start the run\n" + run, run + " # note\n",
                        run + "\n# note", "agents-inc run --model x < p.md\n", "agents-inc dispatch \\\n  --slots s.json\n"):
            with self.subTest(command=command): self._assert_allowed(command)

    def test_a_newline_between_commands_is_still_compound(self):
        run = "agents-inc dispatch --slots s.json --model haiku"
        for command in ("ls\n" + run, run + "\nls", run + "\n\n# note\nls", run + " # note\nrm -rf x", "cd /x\n\n" + run,
                        "< x\n" + run, run + "\n> out", run + "\n(ls)", "agents-inc run --model x < p.md\nls",
                        "$(\n" + run + "\n)", "sh -c '\n" + run + "\n'"):
            with self.subTest(command=command): self._assert_denied(command)


if __name__ == "__main__":
    unittest.main()
