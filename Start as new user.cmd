@echo off
title Wealthwright practice
rem Opens an empty practice copy, to see what a new person sees. It starts over each time and never touches your own data.
call "%~dp0Start Wealthwright.cmd" --new-user %*
