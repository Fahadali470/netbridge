#!/usr/bin/env bash
# Source this file from the repository root or any subdirectory:
#   source scripts/android_env.sh

if [[ -n "${BASH_VERSION:-}" ]]; then
    _nb_source_file="${BASH_SOURCE[0]}"
elif [[ -n "${ZSH_VERSION:-}" ]]; then
    _nb_source_file="${(%):-%N}"
else
    echo "Source this helper from bash or zsh" >&2
    return 1 2>/dev/null || exit 1
fi
_nb_script_dir="$(cd -- "$(dirname -- "$_nb_source_file")" && pwd)"
_nb_project_root="$(cd -- "$_nb_script_dir/.." && pwd)"
_nb_android_sdk="$_nb_project_root/.toolchain/android-sdk"
_nb_android_sdk_alias="${TMPDIR:-/tmp}/netbridge-android-sdk"
_nb_jdk="$_nb_project_root/.toolchain/jdks/jdk-17.0.21.1+2"

if [[ ! -x "$_nb_android_sdk/emulator/emulator" || ! -x "$_nb_android_sdk/platform-tools/adb" ]]; then
    echo "Android SDK is missing under $_nb_android_sdk" >&2
    return 1 2>/dev/null || exit 1
fi
if [[ ! -x "$_nb_jdk/bin/java" ]]; then
    echo "JDK 17 is missing under $_nb_jdk" >&2
    return 1 2>/dev/null || exit 1
fi

if [[ ! -e "$_nb_android_sdk_alias" ]]; then
    ln -s "$_nb_android_sdk" "$_nb_android_sdk_alias" || return 1 2>/dev/null || exit 1
fi
if [[ "$(readlink -f -- "$_nb_android_sdk_alias")" != "$(readlink -f -- "$_nb_android_sdk")" ]]; then
    echo "SDK alias $_nb_android_sdk_alias points to another installation" >&2
    return 1 2>/dev/null || exit 1
fi

export JAVA_HOME="$_nb_jdk"
export ANDROID_HOME="$_nb_android_sdk_alias"
export ANDROID_SDK_ROOT="$_nb_android_sdk_alias"
export ANDROID_USER_HOME="$_nb_project_root/.toolchain/android-user"
export ANDROID_AVD_HOME="$_nb_project_root/.toolchain/android-avds"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"

unset _nb_script_dir _nb_source_file _nb_project_root _nb_android_sdk _nb_android_sdk_alias _nb_jdk
