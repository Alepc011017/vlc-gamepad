project('vlc-gamepad', 'c',
          version: '0.1.0',
          license: 'GPL-2.0-or-later',
          default_options: [
            'c_std=c11',
            'warning_level=2',
            'b_ndebug=if-release',
          ],
          meson_version: '>=0.60.0')

cc = meson.get_compiler('c')

# --- Dependencies -----------------------------------------------------------
# VLC plugin API. The .pc file is named 'vlc-plugin' (Name: "VLC plugin API").
# 'libvlc' is the external libvlc control API and is NOT the right one for an
# in-process module, so we use 'vlc-plugin'.
vlc_dep = dependency('vlc-plugin', required: true)

# SDL2 (dynamic in Phase 0; static linking is a later phase).
sdl2_dep = dependency('sdl2', required: true)

# libm (used by the vendored JSON parser and by SDL2).
m_dep = cc.find_library('m', required: true)

# --- Game controller database header ----------------------------------------
# Generates gamecontrollerdb_bin.h from a text DB. In Phase 0 we use a small
# test DB (tests/gc_db_small.txt); in Phase 1 this input is swapped for the
# full SDL_GameControllerDB gamecontrollerdb.txt.
python3 = find_program('python3')
gen_gc_db = files('scripts/gen_gc_db.py')
gc_db_input = files('tests/gc_db_small.txt')

gc_db_header = custom_target('gamecontrollerdb_bin.h',
                             input: gc_db_input,
                             output: 'gamecontrollerdb_bin.h',
                             command: [python3, gen_gc_db, '@INPUT@', '@OUTPUT@'],
                             depend_files: gen_gc_db,
                             build_by_default: true)

# --- Plugin shared library --------------------------------------------------
# Target name 'vlcgamepad_plugin' with Meson's default name_prefix ('lib') and
# name_suffix ('.so') produces libvlcgamepad_plugin.so, which is what VLC and
# the acceptance checks expect. (The literal instruction name_prefix:'' /
# name_suffix:'plugin' would yield vlcgamepad_plugin.plugin, not a .so.)
#
# -fvisibility=hidden is safe: vlc_module_begin() marks vlc_entry with
# DLL_SYMBOL = __attribute__((visibility("default"))), so the entry point is
# still exported.
plugin_inc = include_directories('.')
# Phase 1A: the plugin now parses profiles with the vendored JSON parser, so
# json.c becomes a plugin source and third_party/json is an include dir.
json_inc = include_directories('third_party/json')

vlcgamepad_plugin = shared_library('vlcgamepad_plugin',
                                    sources: [
                                      'modules/interface/vlcgamepad.c',
                                      'third_party/json/json.c',
                                      gc_db_header,
                                    ],
                                    include_directories: [plugin_inc, json_inc],
                                    dependencies: [vlc_dep, sdl2_dep, m_dep],
                                    # VLC's public headers rely on GNU/POSIX
                                    # extensions (pthread_rwlock_t, strdup, ...),
                                    # which -std=c11 hides unless _GNU_SOURCE is
                                    # defined. VLC's own build does the same.
                                    c_args: ['-D_GNU_SOURCE'],
                                    gnu_symbol_visibility: 'hidden',
                                    install: false)

# --- Smoke test (vendored JSON parser) --------------------------------------
# json.c is vendored from VLC 3.0.x (BSD-2). It is compiled standalone.
# If it produces warnings we would suppress them here with c_args: ['-w'];
# as of now it compiles clean with -Wall -Wextra.
smoke_json_exe = executable('smoke_json',
                            sources: [
                              'tests/smoke_json.c',
                              'third_party/json/json.c',
                            ],
                            include_directories: include_directories('third_party/json'),
                            dependencies: [m_dep],
                            install: false)

test('smoke_json', smoke_json_exe,
     args: [files('tests/profile_example.json')],
     timeout: 30)