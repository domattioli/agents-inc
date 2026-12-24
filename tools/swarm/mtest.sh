#!/bin/bash
# usage: mtest.sh <plugin-dir>  -- runs "claude plugin test" under a shared slot
mkdir -p /tmp/claude-0/s/879253029156/scratchpad/slots; exec 9>/tmp/claude-0/s/879253029156/scratchpad/slots/mod; flock 9; timeout 280 claude plugin test "$1"
