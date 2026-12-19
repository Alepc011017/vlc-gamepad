/*****************************************************************************
 * vlcgamepad.c: Gamepad control interface for VLC
 *****************************************************************************
 * Copyright (C) 2026 vlc-gamepad authors
 *
 * This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation; either version 2 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but WITHOUT
 * ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
 * FITNESS FOR A PARTICULAR PURPOSE. See the GNU General Public License for
 * more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program; if not, write to the Free Software Foundation, Inc.,
 * 51 Franklin Street, Fifth Floor, Boston MA 02110-1301 USA
 *****************************************************************************/

/*****************************************************************************
 * Preamble
 *
 * Phase 1B scope (on top of 1A):
 *   - Modifier buttons (Q42): held-modifier set for the active controller,
 *     binding resolution with modifier priority, validation.
 *   - Repeat (Q41): per-binding repeat with delay/interval, default-on for
 *     seek/volume, timer reset when the effective binding changes.
 *   - Hot config reload (~1 s polling of config.json + profiles).
 *   - Pause heartbeat (runtime/pause, ~500 ms polling).
 *   - enabled=0 -> inert module (VLC_SUCCESS, no thread), explicit log.
 *
 * NOT in 1B (deferred to 1C): configurator UI, OSD, functional
 * deadzone_left/right, v2 actions.
 *****************************************************************************/

#ifdef HAVE_CONFIG_H
# include "config.h"
#endif

#include <vlc_common.h>
#include <vlc_plugin.h>
#include <vlc_interface.h>
#include <vlc_threads.h>
#include <vlc_playlist.h>
#include <vlc_input.h>
#include <vlc_vout.h>
#include <vlc_configuration.h>
#include <vlc_variables.h>

#include <SDL.h>

#include "json.h"
#include "gamecontrollerdb_bin.h"

#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <ctype.h>
#include <errno.h>
#include <limits.h>
#include <time.h>
#include <sys/stat.h>
#include <sys/types.h>

/*****************************************************************************
 * Constants and local types
 *****************************************************************************/
#define GUID_LEN        33      /* 32 hex chars + NUL                        */
#define INPUT_NAME_MAX  48      /* NOT MAX_INPUT: clashes with linux/limits.h */
#define SDL_MAPPING_MAX 1024
#define MAX_BINDINGS    64
#define MAX_REPEAT      16      /* one timer slot per held input              */

typedef enum
{
    ACT_NONE = 0,
    ACT_PLAY_PAUSE,
    ACT_STOP,
    ACT_NEXT,
    ACT_PREV,
    ACT_SEEK_RELATIVE,
    ACT_VOLUME_RELATIVE,
    ACT_MUTE,
    ACT_FULLSCREEN,
} action_id_t;

/* Direction indices for axis edge detection (triggers + stick directions). */
enum
{
    D_TRIG_L = 0,
    D_TRIG_R,
    D_LSL, D_LSR, D_LSU, D_LSD,
    D_RSL, D_RSR, D_RSU, D_RSD,
    D_COUNT
};

static const char *const k_dir_input[D_COUNT] =
{
    "lefttrigger", "righttrigger",
    "leftstick_left", "leftstick_right", "leftstick_up", "leftstick_down",
    "rightstick_left", "rightstick_right", "rightstick_up", "rightstick_down",
};

typedef struct
{
    char        input[INPUT_NAME_MAX];
    char        modifier[INPUT_NAME_MAX]; /* "" == no modifier               */
    action_id_t action;
    int         seconds;            /* seek_relative   */
    int         percent;            /* volume_relative */
    bool        repeat;             /* effective repeat (explicit or default)*/
    bool        repeat_explicit;    /* repeat given in JSON                  */
    int         repeat_delay_ms;    /* per-binding override, 0 == profile    */
    int         repeat_interval_ms; /* per-binding override, 0 == profile    */
} binding_t;

typedef struct
{
    bool     loaded;             /* a profile file was used (vs in-memory)   */
    char     guid[GUID_LEN];
    double   deadzone;           /* global stick deadzone                    */
    double   deadzone_left;      /* 0 == use global deadzone for left stick  */
    double   deadzone_right;     /* 0 == use global deadzone for right stick */
    double   trigger_threshold;
    int      repeat_delay_ms;
    int      repeat_interval_ms;
    char     sdl_mapping[SDL_MAPPING_MAX];
    binding_t bindings[MAX_BINDINGS];
    int      n_bindings;
} profile_t;

typedef struct ctrl_node
{
    SDL_JoystickID      instance_id;
    char                guid[GUID_LEN];
    SDL_GameController *gc;
    profile_t           profile;
    struct ctrl_node   *next;
} ctrl_node_t;

/* One active repeat timer, keyed by input name. */
typedef struct
{
    bool        active;
    char        input[INPUT_NAME_MAX];
    action_id_t action;
    int         seconds;
    int         percent;
    int         delay_ms;
    int         interval_ms;
    Uint64      next_fire;      /* monotonic ms                              */
} repeat_slot_t;

/* Stat signature for hot-reload change detection. */
typedef struct
{
    bool    exists;
    long    mtime_sec;
    long    mtime_nsec;
    long    size;
} file_sig_t;

struct sys_t
{
    vlc_thread_t   thread;
    atomic_bool    stop;
    vlc_object_t  *obj;
    intf_thread_t *intf;
    playlist_t    *pl;

    char          *config_dir;

    ctrl_node_t   *q_head;        /* FIFO: head == active controller         */
    ctrl_node_t   *q_tail;

    bool           edge[D_COUNT];           /* axis edge-detection state     */
    bool           modifier_held[SDL_CONTROLLER_BUTTON_MAX]; /* held buttons */
    repeat_slot_t  repeat[MAX_REPEAT];

    /* pause heartbeat */
    bool           paused;
    bool           pause_transition_logged;
    bool           pause_clock_warned;
    Uint64         last_pause_ms;

    /* hot reload */
    Uint64         last_reload_ms;
    char           cfg_path[PATH_MAX];
    file_sig_t     cfg_sig;
    char           guid_path[PATH_MAX];
    file_sig_t     guid_sig;
    char           def_path[PATH_MAX];
    file_sig_t     def_sig;
    bool           sigs_valid;
};

/*****************************************************************************
 * Local prototypes
 *****************************************************************************/
static int  Open   (vlc_object_t *);
static void Close  (vlc_object_t *);
static void *Thread(void *);

/*****************************************************************************
 * Module descriptor
 *****************************************************************************/
#define MODULE_STRING "vlcgamepad"

vlc_module_begin ()
    set_shortname("vlcgamepad")
    set_description("Gamepad control for VLC")
    set_category(CAT_INTERFACE)
    set_subcategory(SUBCAT_INTERFACE_CONTROL)
    set_capability("interface", 0)
    add_bool("vlcgamepad-enabled", true, "Gamepad control for VLC",
             "Enable gamepad control", true)
    set_callbacks(Open, Close)
vlc_module_end ()

/*****************************************************************************
 * Time base
 *****************************************************************************/
/* Monotonic milliseconds, for repeat timers. */
static Uint64 NowMs(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (Uint64)ts.tv_sec * 1000u + (Uint64)(ts.tv_nsec / 1000000);
}

/* Wall-clock epoch milliseconds, for the pause heartbeat (configurator and
 * plugin must agree on the clock; epoch ms is what runtime/pause stores). */
static Uint64 NowEpochMs(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (Uint64)ts.tv_sec * 1000u + (Uint64)(ts.tv_nsec / 1000000);
}

/*****************************************************************************
 * Small helpers
 *****************************************************************************/
static bool FileExists(const char *path)
{
    struct stat st;
    return stat(path, &st) == 0;
}

static char *ReadFile(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (f == NULL)
        return NULL;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
    long sz = ftell(f);
    if (sz < 0) { fclose(f); return NULL; }
    rewind(f);
    char *buf = malloc((size_t)sz + 1);
    if (buf == NULL) { fclose(f); return NULL; }
    size_t n = fread(buf, 1, (size_t)sz, f);
    fclose(f);
    buf[n] = '\0';
    return buf;
}

static bool MkdirP(const char *path)
{
    char tmp[PATH_MAX];
    size_t len = strlen(path);
    if (len == 0 || len >= sizeof(tmp))
        return false;
    memcpy(tmp, path, len + 1);
    while (len > 1 && tmp[--len] == '/')
        tmp[len] = '\0';
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(tmp, 0755) != 0 && errno != EEXIST)
                return false;
            *p = '/';
        }
    }
    if (mkdir(tmp, 0755) != 0 && errno != EEXIST)
        return false;
    return true;
}

static bool GuidLower(char *s)
{
    bool had_upper = false;
    for (char *p = s; *p; p++) {
        if (*p >= 'A' && *p <= 'Z') {
            *p = (char)(*p - 'A' + 'a');
            had_upper = true;
        }
    }
    return had_upper;
}

static json_value *jget(json_value *obj, const char *name)
{
    if (obj == NULL || obj->type != json_object)
        return NULL;
    for (unsigned int i = 0; i < obj->u.object.length; i++) {
        if (strcmp(obj->u.object.values[i].name, name) == 0)
            return obj->u.object.values[i].value;
    }
    return NULL;
}

static file_sig_t GetSig(const char *path)
{
    file_sig_t s = { .exists = false, .mtime_sec = 0, .mtime_nsec = 0, .size = 0 };
    struct stat st;
    if (stat(path, &st) == 0) {
        s.exists = true;
        s.mtime_sec = (long)st.st_mtim.tv_sec;
        s.mtime_nsec = (long)st.st_mtim.tv_nsec;
        s.size = (long)st.st_size;
    }
    return s;
}

static bool SigEq(const file_sig_t *a, const file_sig_t *b)
{
    return a->exists == b->exists && a->mtime_sec == b->mtime_sec &&
           a->mtime_nsec == b->mtime_nsec && a->size == b->size;
}

/*****************************************************************************
 * Input vocabulary / action name mapping
 *****************************************************************************/
static const char *const k_valid_inputs[] =
{
    "a", "b", "x", "y", "back", "guide", "start",
    "leftstick", "rightstick", "leftshoulder", "rightshoulder",
    "dpup", "dpdown", "dpleft", "dpright",
    "misc1", "paddle1", "paddle2", "paddle3", "paddle4", "touchpad",
    "lefttrigger", "righttrigger",
    "leftstick_left", "leftstick_right", "leftstick_up", "leftstick_down",
    "rightstick_left", "rightstick_right", "rightstick_up", "rightstick_down",
};

/* Only SDL buttons are valid modifiers (not triggers, not stick directions). */
static const char *const k_modifier_buttons[] =
{
    "a", "b", "x", "y", "back", "guide", "start",
    "leftstick", "rightstick", "leftshoulder", "rightshoulder",
    "dpup", "dpdown", "dpleft", "dpright",
    "misc1", "paddle1", "paddle2", "paddle3", "paddle4", "touchpad",
};

static bool NameInList(const char *const *list, size_t n, const char *name)
{
    for (size_t i = 0; i < n; i++)
        if (strcmp(list[i], name) == 0)
            return true;
    return false;
}

static bool IsValidInput(const char *name)
{
    return NameInList(k_valid_inputs,
                      sizeof(k_valid_inputs) / sizeof(k_valid_inputs[0]), name);
}

static bool IsValidModifier(const char *name)
{
    return NameInList(k_modifier_buttons,
                      sizeof(k_modifier_buttons) / sizeof(k_modifier_buttons[0]),
                      name);
}

static action_id_t ActionFromName(const char *name)
{
    if (strcmp(name, "play_pause") == 0)      return ACT_PLAY_PAUSE;
    if (strcmp(name, "stop") == 0)            return ACT_STOP;
    if (strcmp(name, "next") == 0)            return ACT_NEXT;
    if (strcmp(name, "prev") == 0)            return ACT_PREV;
    if (strcmp(name, "seek_relative") == 0)   return ACT_SEEK_RELATIVE;
    if (strcmp(name, "volume_relative") == 0) return ACT_VOLUME_RELATIVE;
    if (strcmp(name, "mute") == 0)            return ACT_MUTE;
    if (strcmp(name, "fullscreen") == 0)      return ACT_FULLSCREEN;
    return ACT_NONE;
}

static bool ActionIsRepeatable(action_id_t a)
{
    return a == ACT_SEEK_RELATIVE || a == ACT_VOLUME_RELATIVE;
}

/*****************************************************************************
 * Config dir + config.json / user DB
 *****************************************************************************/
static void ConfigDirInit(struct sys_t *sys)
{
    vlc_object_t *obj = sys->obj;
    const char *override = getenv("VLCGAMEPAD_CONFIG_DIR");
    char *base = NULL;

    if (override != NULL && override[0] != '\0') {
        base = strdup(override);
    } else {
        char *cfg = config_GetUserDir(VLC_CONFIG_DIR);
        if (cfg != NULL) {
            if (asprintf(&base, "%s/vlc-gamepad", cfg) < 0)
                base = NULL;
            free(cfg);
        }
    }

    if (base == NULL) {
        msg_Warn(obj, "vlcgamepad: cannot compute config dir; "
                  "continuing with in-memory defaults");
        return;
    }
    if (!MkdirP(base))
        msg_Warn(obj, "vlcgamepad: cannot create config dir %s: %s",
                 base, strerror(errno));
    sys->config_dir = base;
    msg_Info(obj, "vlcgamepad: config dir = %s", base);
}

/* Read config.json's user_db_path and (re)load that DB. Safe to call
 * repeatedly (hot reload). Returns true if config.json was read+parsed. */
static bool LoadUserDb(struct sys_t *sys)
{
    vlc_object_t *obj = sys->obj;
    if (sys->config_dir == NULL)
        return false;

    char path[PATH_MAX];
    snprintf(path, sizeof(path), "%s/config.json", sys->config_dir);
    if (!FileExists(path))
        return false;

    char *txt = ReadFile(path);
    if (txt == NULL) {
        msg_Warn(obj, "vlcgamepad: cannot read %s", path);
        return false;
    }
    json_value *root = json_parse(txt);
    if (root == NULL) {
        msg_Warn(obj, "vlcgamepad: %s: JSON parse error; using defaults", path);
        free(txt);
        return false;
    }
    json_value *sv = jget(root, "schema_version");
    if (sv == NULL || sv->type != json_integer || sv->u.integer != 1)
        msg_Warn(obj, "vlcgamepad: %s: schema_version missing or != 1; "
                  "using defaults", path);

    json_value *udb = jget(root, "user_db_path");
    if (udb != NULL && udb->type == json_string && udb->u.string.length > 0) {
        const char *p = udb->u.string.ptr;
        char resolved[PATH_MAX];
        if (p[0] == '/')
            snprintf(resolved, sizeof(resolved), "%s", p);
        else
            snprintf(resolved, sizeof(resolved), "%s/%s", sys->config_dir, p);

        SDL_RWops *rw = SDL_RWFromFile(resolved, "rb");
        if (rw == NULL) {
            msg_Warn(obj, "vlcgamepad: user_db_path %s cannot be opened: %s",
                     resolved, SDL_GetError());
        } else {
            int n = SDL_GameControllerAddMappingsFromRW(rw, 1);
            if (n > 0)
                msg_Info(obj, "vlcgamepad: user DB %s added %d mappings",
                         resolved, n);
            else
                msg_Warn(obj, "vlcgamepad: user DB %s added %d mappings",
                         resolved, n);
        }
    }
    json_value_free(root);
    free(txt);
    return true;
}

/*****************************************************************************
 * Profile parsing / validation
 *****************************************************************************/
static void ProfileInitDefaults(profile_t *p, const char *guid)
{
    memset(p, 0, sizeof(*p));
    p->loaded = false;
    p->deadzone = 0.25;
    p->trigger_threshold = 0.5;
    p->repeat_delay_ms = 400;
    p->repeat_interval_ms = 150;
    if (guid != NULL)
        snprintf(p->guid, sizeof(p->guid), "%s", guid);
}

static bool ParseProfile(const char *text, const char *expect_guid,
                         const char *srcname, vlc_object_t *obj,
                         profile_t *out)
{
    json_value *root = json_parse(text);
    if (root == NULL) {
        msg_Warn(obj, "vlcgamepad: %s: JSON parse error; profile ignored",
                 srcname);
        return false;
    }

    json_value *sv = jget(root, "schema_version");
    if (sv == NULL || sv->type != json_integer || sv->u.integer != 1) {
        msg_Warn(obj, "vlcgamepad: %s: schema_version missing or != 1; "
                  "profile ignored", srcname);
        json_value_free(root);
        return false;
    }

    if (expect_guid != NULL) {
        json_value *g = jget(root, "guid");
        if (g != NULL && g->type == json_string) {
            char tmp[GUID_LEN];
            snprintf(tmp, sizeof(tmp), "%.*s", (int)sizeof(tmp) - 1,
                     g->u.string.ptr);
            GuidLower(tmp);
            if (strcmp(tmp, expect_guid) != 0)
                msg_Warn(obj, "vlcgamepad: %s: guid field \"%s\" differs from "
                          "filename \"%s\"; using filename", srcname, tmp,
                          expect_guid);
        }
    }

    json_value *en = jget(root, "enabled");
    if (en != NULL && en->type == json_boolean && !en->u.boolean) {
        msg_Info(obj, "vlcgamepad: %s: profile disabled", srcname);
        json_value_free(root);
        return false;
    }

    ProfileInitDefaults(out, expect_guid);

    json_value *dz = jget(root, "deadzone");
    if (dz != NULL && (dz->type == json_double || dz->type == json_integer)) {
        double v = (dz->type == json_double) ? dz->u.dbl : (double)dz->u.integer;
        if (v >= 0.0 && v <= 1.0) out->deadzone = v;
        else msg_Warn(obj, "vlcgamepad: %s: deadzone %f out of [0,1]; default",
                      srcname, v);
    }
    json_value *tt = jget(root, "trigger_threshold");
    if (tt != NULL && (tt->type == json_double || tt->type == json_integer)) {
        double v = (tt->type == json_double) ? tt->u.dbl : (double)tt->u.integer;
        if (v >= 0.0 && v <= 1.0) out->trigger_threshold = v;
        else msg_Warn(obj, "vlcgamepad: %s: trigger_threshold %f out of [0,1]; "
                          "default", srcname, v);
    }

    json_value *rd = jget(root, "repeat_delay_ms");
    if (rd != NULL && rd->type == json_integer && rd->u.integer > 0)
        out->repeat_delay_ms = (int)rd->u.integer;
    json_value *ri = jget(root, "repeat_interval_ms");
    if (ri != NULL && ri->type == json_integer && ri->u.integer > 0)
        out->repeat_interval_ms = (int)ri->u.integer;

    /* deadzone_left / deadzone_right: optional per-stick override. 0 or absent
     * means "use the global deadzone" for that stick. */
    json_value *dzl = jget(root, "deadzone_left");
    if (dzl != NULL && (dzl->type == json_double || dzl->type == json_integer)) {
        double v = (dzl->type == json_double) ? dzl->u.dbl : (double)dzl->u.integer;
        if (v >= 0.0 && v <= 1.0) out->deadzone_left = v;
        else msg_Warn(obj, "vlcgamepad: %s: deadzone_left %f out of [0,1]; "
                          "using global", srcname, v);
    }
    json_value *dzr = jget(root, "deadzone_right");
    if (dzr != NULL && (dzr->type == json_double || dzr->type == json_integer)) {
        double v = (dzr->type == json_double) ? dzr->u.dbl : (double)dzr->u.integer;
        if (v >= 0.0 && v <= 1.0) out->deadzone_right = v;
        else msg_Warn(obj, "vlcgamepad: %s: deadzone_right %f out of [0,1]; "
                          "using global", srcname, v);
    }
    msg_Dbg(obj, "vlcgamepad: %s: effective deadzone left=%s right=%s "
             "(global=%f)", srcname,
             out->deadzone_left > 0.0 ? "per-stick" : "global",
             out->deadzone_right > 0.0 ? "per-stick" : "global",
             out->deadzone);

    json_value *sm = jget(root, "sdl_mapping");
    if (sm != NULL && sm->type == json_string)
        snprintf(out->sdl_mapping, sizeof(out->sdl_mapping), "%s",
                 sm->u.string.ptr);

    json_value *bl = jget(root, "bindings");
    if (bl != NULL && bl->type == json_array) {
        for (unsigned int i = 0;
             i < bl->u.array.length && out->n_bindings < MAX_BINDINGS; i++) {
            json_value *b = bl->u.array.values[i];
            if (b == NULL || b->type != json_object) {
                msg_Warn(obj, "vlcgamepad: %s: binding %u not an object; skipped",
                         srcname, i);
                continue;
            }
            json_value *in = jget(b, "input");
            if (in == NULL || in->type != json_string) {
                msg_Warn(obj, "vlcgamepad: %s: binding %u missing input; skipped",
                         srcname, i);
                continue;
            }
            const char *iname = in->u.string.ptr;
            if (!IsValidInput(iname)) {
                msg_Warn(obj, "vlcgamepad: %s: binding %u unknown input \"%s\"; "
                          "skipped", srcname, i, iname);
                continue;
            }
            json_value *ac = jget(b, "action");
            if (ac == NULL || ac->type != json_string) {
                msg_Warn(obj, "vlcgamepad: %s: binding %u missing action; skipped",
                         srcname, i);
                continue;
            }
            action_id_t action = ActionFromName(ac->u.string.ptr);
            if (action == ACT_NONE) {
                msg_Warn(obj, "vlcgamepad: %s: binding %u unknown action \"%s\"; "
                          "skipped", srcname, i, ac->u.string.ptr);
                continue;
            }

            binding_t nb;
            memset(&nb, 0, sizeof(nb));
            snprintf(nb.input, sizeof(nb.input), "%s", iname);
            nb.action = action;

            /* modifier */
            json_value *mod = jget(b, "modifier");
            if (mod != NULL && mod->type == json_string &&
                mod->u.string.length > 0) {
                snprintf(nb.modifier, sizeof(nb.modifier), "%s",
                         mod->u.string.ptr);
                if (strcmp(nb.modifier, iname) == 0) {
                    msg_Warn(obj, "vlcgamepad: %s: binding %u modifier == input; "
                              "skipped", srcname, i);
                    continue;
                }
                if (!IsValidModifier(nb.modifier)) {
                    msg_Warn(obj, "vlcgamepad: %s: binding %u modifier \"%s\" is "
                              "not a button; skipped", srcname, i, nb.modifier);
                    continue;
                }
            }

            /* params */
            json_value *params = jget(b, "params");
            if (action == ACT_SEEK_RELATIVE) {
                json_value *sec = (params != NULL) ? jget(params, "seconds") : NULL;
                if (sec == NULL || sec->type != json_integer) {
                    msg_Warn(obj, "vlcgamepad: %s: binding %u seek_relative "
                              "requires integer seconds; skipped", srcname, i);
                    continue;
                }
                long s = sec->u.integer;
                if (s == 0 || s < -600 || s > 600) {
                    msg_Warn(obj, "vlcgamepad: %s: binding %u seconds %ld out of "
                              "range (0<|s|<=600); skipped", srcname, i, s);
                    continue;
                }
                nb.seconds = (int)s;
            } else if (action == ACT_VOLUME_RELATIVE) {
                json_value *pc = (params != NULL) ? jget(params, "percent") : NULL;
                if (pc == NULL || pc->type != json_integer) {
                    msg_Warn(obj, "vlcgamepad: %s: binding %u volume_relative "
                              "requires integer percent; skipped", srcname, i);
                    continue;
                }
                nb.percent = (int)pc->u.integer;
            }

            /* repeat */
            json_value *rp = jget(b, "repeat");
            if (rp != NULL && rp->type == json_boolean) {
                nb.repeat_explicit = true;
                nb.repeat = rp->u.boolean;
            }
            json_value *rdl = jget(b, "repeat_delay_ms");
            if (rdl != NULL && rdl->type == json_integer && rdl->u.integer > 0)
                nb.repeat_delay_ms = (int)rdl->u.integer;
            json_value *ril = jget(b, "repeat_interval_ms");
            if (ril != NULL && ril->type == json_integer && ril->u.integer > 0)
                nb.repeat_interval_ms = (int)ril->u.integer;

            if (!ActionIsRepeatable(action)) {
                if (nb.repeat_explicit && nb.repeat)
                    msg_Warn(obj, "vlcgamepad: %s: binding %u repeat ignored for "
                              "non-repeatable action \"%s\"", srcname, i,
                              ac->u.string.ptr);
                if (nb.repeat_delay_ms || nb.repeat_interval_ms)
                    msg_Warn(obj, "vlcgamepad: %s: binding %u repeat_*_ms ignored "
                              "for non-repeatable action", srcname, i);
                nb.repeat = false;
                nb.repeat_delay_ms = nb.repeat_interval_ms = 0;
            } else if (!nb.repeat_explicit) {
                nb.repeat = true; /* default-on for seek/volume */
            }

            /* duplicate input+modifier -> first wins, warn and skip dup */
            bool dup = false;
            for (int k = 0; k < out->n_bindings; k++) {
                if (strcmp(out->bindings[k].input, nb.input) == 0 &&
                    strcmp(out->bindings[k].modifier, nb.modifier) == 0) {
                    dup = true; break;
                }
            }
            if (dup) {
                msg_Warn(obj, "vlcgamepad: %s: binding %u duplicate "
                          "input+modifier (\"%s\",\"%s\"); skipped (first wins)",
                         srcname, i, nb.input, nb.modifier);
                continue;
            }

            out->bindings[out->n_bindings++] = nb;
        }
    }

    out->loaded = true;
    json_value_free(root);
    return true;
}

/* Load profile for a GUID into *out_path (if non-NULL, the file actually
 * used). Selection: profiles/<GUID>.json -> profiles/default.json ->
 * in-memory defaults. Never fails hard. */
static void LoadProfileForGuid(struct sys_t *sys, const char *guid,
                               profile_t *out, char *out_path, size_t out_sz)
{
    vlc_object_t *obj = sys->obj;
    ProfileInitDefaults(out, guid);
    if (out_path != NULL && out_sz > 0)
        out_path[0] = '\0';

    if (sys->config_dir == NULL) {
        msg_Info(obj, "vlcgamepad: no config dir; in-memory defaults for %s",
                 guid);
        return;
    }

    char path[PATH_MAX];

    snprintf(path, sizeof(path), "%s/profiles/%s.json", sys->config_dir, guid);
    if (FileExists(path)) {
        char *txt = ReadFile(path);
        if (txt != NULL) {
            if (ParseProfile(txt, guid, path, obj, out)) {
                free(txt);
                if (out_path != NULL) snprintf(out_path, out_sz, "%s", path);
                msg_Info(obj, "vlcgamepad: loaded profile %s (%d bindings)",
                         path, out->n_bindings);
                return;
            }
            free(txt);
            msg_Warn(obj, "vlcgamepad: profile %s ignored; falling back", path);
        } else {
            msg_Warn(obj, "vlcgamepad: cannot read %s", path);
        }
    }

    snprintf(path, sizeof(path), "%s/profiles/default.json", sys->config_dir);
    if (FileExists(path)) {
        char *txt = ReadFile(path);
        if (txt != NULL) {
            if (ParseProfile(txt, NULL, path, obj, out)) {
                free(txt);
                if (out_path != NULL) snprintf(out_path, out_sz, "%s", path);
                msg_Info(obj, "vlcgamepad: loaded default profile %s "
                          "(%d bindings)", path, out->n_bindings);
                return;
            }
            free(txt);
            msg_Warn(obj, "vlcgamepad: default profile %s ignored", path);
        } else {
            msg_Warn(obj, "vlcgamepad: cannot read %s", path);
        }
    }

    msg_Info(obj, "vlcgamepad: no profile for %s; in-memory defaults "
              "(no bindings)", guid);
}

/*****************************************************************************
 * FIFO queue + per-controller state reset
 *****************************************************************************/
static void QueueEnqueue(struct sys_t *sys, ctrl_node_t *node)
{
    node->next = NULL;
    if (sys->q_tail != NULL) sys->q_tail->next = node;
    else                      sys->q_head = node;
    sys->q_tail = node;
}

static ctrl_node_t *QueueDequeue(struct sys_t *sys, SDL_JoystickID id)
{
    ctrl_node_t *prev = NULL, *cur = sys->q_head;
    while (cur != NULL && cur->instance_id != id) { prev = cur; cur = cur->next; }
    if (cur == NULL) return NULL;
    if (prev != NULL) prev->next = cur->next;
    else              sys->q_head = cur->next;
    if (cur == sys->q_tail) sys->q_tail = prev;
    cur->next = NULL;
    return cur;
}

static void ResetEdges(struct sys_t *sys)
{
    memset(sys->edge, 0, sizeof(sys->edge));
}

static void ResetControllerState(struct sys_t *sys)
{
    ResetEdges(sys);
    memset(sys->modifier_held, 0, sizeof(sys->modifier_held));
    memset(sys->repeat, 0, sizeof(sys->repeat));
}

static void FreeQueue(struct sys_t *sys)
{
    ctrl_node_t *cur = sys->q_head;
    while (cur != NULL) {
        ctrl_node_t *next = cur->next;
        if (cur->gc != NULL) SDL_GameControllerClose(cur->gc);
        free(cur);
        cur = next;
    }
    sys->q_head = sys->q_tail = NULL;
}

/*****************************************************************************
 * Action layer
 *****************************************************************************/
static void RunActionEx(struct sys_t *sys, action_id_t action,
                        int seconds, int percent)
{
    vlc_object_t *obj = sys->obj;
    playlist_t *pl = sys->pl;
    if (pl == NULL) return;

    switch (action) {
        case ACT_PLAY_PAUSE:
            playlist_TogglePause(pl);
            msg_Info(obj, "vlcgamepad: action play_pause");
            break;
        case ACT_STOP:
            playlist_Stop(pl);
            msg_Info(obj, "vlcgamepad: action stop");
            break;
        case ACT_NEXT:
            playlist_Next(pl);
            msg_Info(obj, "vlcgamepad: action next");
            break;
        case ACT_PREV:
            playlist_Prev(pl);
            msg_Info(obj, "vlcgamepad: action prev");
            break;
        case ACT_SEEK_RELATIVE: {
            input_thread_t *input = playlist_CurrentInput(pl);
            if (input == NULL) {
                msg_Dbg(obj, "vlcgamepad: seek_relative: no current input");
                break;
            }
            if (!var_GetBool(input, "can-seek")) {
                msg_Dbg(obj, "vlcgamepad: seek_relative: input cannot seek");
                vlc_object_release(input);
                break;
            }
            var_SetInteger(input, "time-offset",
                           (vlc_tick_t)seconds * CLOCK_FREQ);
            msg_Info(obj, "vlcgamepad: action seek_relative seconds=%d", seconds);
            vlc_object_release(input);
            break;
        }
        case ACT_VOLUME_RELATIVE: {
            float cur = playlist_VolumeGet(pl);
            if (cur < 0.0f) cur = 0.0f;
            if (cur > 1.0f) cur = 1.0f;
            float v = cur + (float)percent / 100.0f;
            if (v < 0.0f) v = 0.0f;
            if (v > 1.0f) v = 1.0f;
            playlist_VolumeSet(pl, v);
            msg_Info(obj, "vlcgamepad: action volume_relative percent=%d "
                      "-> volume=%.2f", percent, (double)v);
            break;
        }
        case ACT_MUTE:
            playlist_MuteToggle(pl);
            msg_Info(obj, "vlcgamepad: action mute");
            break;
        case ACT_FULLSCREEN: {
            input_thread_t *input = playlist_CurrentInput(pl);
            vout_thread_t *vout = (input != NULL) ? input_GetVout(input) : NULL;
            if (vout != NULL) {
                var_ToggleBool(vout, "fullscreen");
                msg_Info(obj, "vlcgamepad: action fullscreen (vout)");
                vlc_object_release(vout);
            } else {
                var_ToggleBool(pl, "fullscreen");
                if (input == NULL)
                    msg_Warn(obj, "vlcgamepad: action fullscreen had no effect "
                              "(no media playing)");
                else
                    msg_Info(obj, "vlcgamepad: action fullscreen (playlist)");
            }
            if (input != NULL) vlc_object_release(input);
            break;
        }
        default: break;
    }
}

/*****************************************************************************
 * Repeat timers
 *****************************************************************************/
static void RepeatStart(struct sys_t *sys, const char *input,
                        const binding_t *b, const profile_t *prof)
{
    repeat_slot_t *slot = NULL;
    for (int i = 0; i < MAX_REPEAT; i++) {
        if (sys->repeat[i].active &&
            strcmp(sys->repeat[i].input, input) == 0) { slot = &sys->repeat[i]; break; }
    }
    if (slot == NULL) {
        for (int i = 0; i < MAX_REPEAT; i++)
            if (!sys->repeat[i].active) { slot = &sys->repeat[i]; break; }
    }
    if (slot == NULL) {
        msg_Dbg(sys->obj, "vlcgamepad: no free repeat slot for \"%s\"", input);
        return;
    }
    slot->active = true;
    snprintf(slot->input, sizeof(slot->input), "%s", input);
    slot->action = b->action;
    slot->seconds = b->seconds;
    slot->percent = b->percent;
    slot->delay_ms = (b->repeat_delay_ms > 0) ? b->repeat_delay_ms
                                              : prof->repeat_delay_ms;
    slot->interval_ms = (b->repeat_interval_ms > 0) ? b->repeat_interval_ms
                                                    : prof->repeat_interval_ms;
    slot->next_fire = NowMs() + (Uint64)slot->delay_ms;
}

static void RepeatStop(struct sys_t *sys, const char *input)
{
    for (int i = 0; i < MAX_REPEAT; i++) {
        if (sys->repeat[i].active &&
            strcmp(sys->repeat[i].input, input) == 0)
            sys->repeat[i].active = false;
    }
}

static void RepeatProcess(struct sys_t *sys)
{
    if (sys->paused) return;
    Uint64 now = NowMs();
    for (int i = 0; i < MAX_REPEAT; i++) {
        repeat_slot_t *s = &sys->repeat[i];
        if (!s->active) continue;
        if (now >= s->next_fire) {
            RunActionEx(sys, s->action, s->seconds, s->percent);
            s->next_fire = now + (Uint64)s->interval_ms;
        }
    }
}

/*****************************************************************************
 * Binding resolution (modifier-aware) + dispatch
 *****************************************************************************/
static bool ModifierHeld(const struct sys_t *sys, const char *modifier)
{
    if (modifier == NULL || modifier[0] == '\0') return false;
    SDL_GameControllerButton btn = SDL_GameControllerGetButtonFromString(modifier);
    if (btn == SDL_CONTROLLER_BUTTON_INVALID) return false;
    int idx = (int)btn;
    if (idx < 0 || idx >= SDL_CONTROLLER_BUTTON_MAX) return false;
    return sys->modifier_held[idx];
}

/* Modifier priority: first binding with a held modifier wins; else the first
 * binding without modifier. */
static const binding_t *ResolveBinding(const profile_t *p, const char *input,
                                       const struct sys_t *sys)
{
    const binding_t *fallback = NULL;
    for (int i = 0; i < p->n_bindings; i++) {
        const binding_t *b = &p->bindings[i];
        if (strcmp(b->input, input) != 0) continue;
        if (b->modifier[0] != '\0') {
            if (ModifierHeld(sys, b->modifier))
                return b;
        } else if (fallback == NULL) {
            fallback = b;
        }
    }
    return fallback;
}

/* When a modifier is pressed/released, re-resolve every active repeat slot;
 * if its effective binding changed, update it and RESET the timer (delay then
 * interval), per Q41. */
static void OnModifierChanged(struct sys_t *sys)
{
    ctrl_node_t *node = sys->q_head;
    if (node == NULL) return;
    for (int i = 0; i < MAX_REPEAT; i++) {
        repeat_slot_t *s = &sys->repeat[i];
        if (!s->active) continue;
        const binding_t *b = ResolveBinding(&node->profile, s->input, sys);
        if (b == NULL || !b->repeat) { s->active = false; continue; }
        if (b->action != s->action || b->seconds != s->seconds ||
            b->percent != s->percent) {
            s->action = b->action;
            s->seconds = b->seconds;
            s->percent = b->percent;
            s->delay_ms = (b->repeat_delay_ms > 0) ? b->repeat_delay_ms
                                                   : node->profile.repeat_delay_ms;
            s->interval_ms = (b->repeat_interval_ms > 0) ? b->repeat_interval_ms
                                                         : node->profile.repeat_interval_ms;
            s->next_fire = NowMs() + (Uint64)s->delay_ms; /* reset */
        }
    }
}

static void TriggerInput(struct sys_t *sys, ctrl_node_t *node,
                         const char *input)
{
    if (sys->paused) {
        msg_Dbg(sys->obj, "vlcgamepad: paused; ignoring input \"%s\"", input);
        return;
    }
    const binding_t *b = ResolveBinding(&node->profile, input, sys);
    if (b == NULL) {
        msg_Dbg(sys->obj, "vlcgamepad: no binding for input \"%s\"", input);
        return;
    }
    RunActionEx(sys, b->action, b->seconds, b->percent);
    if (b->repeat)
        RepeatStart(sys, input, b, &node->profile);
}

static void ReleaseInput(struct sys_t *sys, const char *input)
{
    RepeatStop(sys, input);
}

/* Edge-detect one axis direction: rising edge triggers (and may start repeat),
 * falling edge stops repeat. */
static void HandleDir(struct sys_t *sys, ctrl_node_t *node, int dir,
                      bool now_active)
{
    const char *input = k_dir_input[dir];
    if (now_active && !sys->edge[dir])
        TriggerInput(sys, node, input);
    else if (!now_active && sys->edge[dir])
        ReleaseInput(sys, input);
    sys->edge[dir] = now_active;
}

static void DispatchButtonDown(struct sys_t *sys, ctrl_node_t *node,
                               SDL_GameControllerButton btn)
{
    const char *name = SDL_GameControllerGetStringForButton(btn);
    if (name == NULL) return;
    int idx = (int)btn;
    if (idx >= 0 && idx < SDL_CONTROLLER_BUTTON_MAX)
        sys->modifier_held[idx] = true;
    OnModifierChanged(sys);
    msg_Info(sys->obj, "vlcgamepad: button %s (instance=%d)", name,
             (int)node->instance_id);
    TriggerInput(sys, node, name);
}

static void DispatchButtonUp(struct sys_t *sys, ctrl_node_t *node,
                             SDL_GameControllerButton btn)
{
    const char *name = SDL_GameControllerGetStringForButton(btn);
    if (name == NULL) return;
    int idx = (int)btn;
    if (idx >= 0 && idx < SDL_CONTROLLER_BUTTON_MAX)
        sys->modifier_held[idx] = false;
    OnModifierChanged(sys);
    ReleaseInput(sys, name);
    msg_Dbg(sys->obj, "vlcgamepad: button up %s (instance=%d)", name,
            (int)node->instance_id);
}

static void DispatchAxis(struct sys_t *sys, ctrl_node_t *node,
                         SDL_GameControllerAxis axis, Sint16 value)
{
    const profile_t *p = &node->profile;
    /* Per-stick deadzone: deadzone_left/right override the global when > 0. */
    double dz_l = (p->deadzone_left  > 0.0 ? p->deadzone_left  : p->deadzone) * 32767.0;
    double dz_r = (p->deadzone_right > 0.0 ? p->deadzone_right : p->deadzone) * 32767.0;
    double thr  = p->trigger_threshold * 32767.0;

    switch (axis) {
        case SDL_CONTROLLER_AXIS_TRIGGERLEFT:
            HandleDir(sys, node, D_TRIG_L, value >= (Sint16)thr); break;
        case SDL_CONTROLLER_AXIS_TRIGGERRIGHT:
            HandleDir(sys, node, D_TRIG_R, value >= (Sint16)thr); break;
        case SDL_CONTROLLER_AXIS_LEFTX:
            HandleDir(sys, node, D_LSL, value <= -(Sint16)dz_l);
            HandleDir(sys, node, D_LSR, value >= (Sint16)dz_l); break;
        case SDL_CONTROLLER_AXIS_LEFTY:
            HandleDir(sys, node, D_LSU, value <= -(Sint16)dz_l);
            HandleDir(sys, node, D_LSD, value >= (Sint16)dz_l); break;
        case SDL_CONTROLLER_AXIS_RIGHTX:
            HandleDir(sys, node, D_RSL, value <= -(Sint16)dz_r);
            HandleDir(sys, node, D_RSR, value >= (Sint16)dz_r); break;
        case SDL_CONTROLLER_AXIS_RIGHTY:
            HandleDir(sys, node, D_RSU, value <= -(Sint16)dz_r);
            HandleDir(sys, node, D_RSD, value >= (Sint16)dz_r); break;
        default: break;
    }
}

/*****************************************************************************
 * Pause heartbeat (runtime/pause)
 *****************************************************************************/
static void SetPaused(struct sys_t *sys, bool p)
{
    if (p == sys->paused) return;
    sys->paused = p;
    if (!sys->pause_transition_logged || true) {
        msg_Dbg(sys->obj, "vlcgamepad: %s", p ? "paused (inputs ignored)"
                                              : "resumed");
    }
    sys->pause_transition_logged = true;
}

static void UpdatePause(struct sys_t *sys)
{
    if (sys->config_dir == NULL) { SetPaused(sys, false); return; }

    char path[PATH_MAX];
    snprintf(path, sizeof(path), "%s/runtime/pause", sys->config_dir);
    if (!FileExists(path)) { SetPaused(sys, false); return; }

    char *txt = ReadFile(path);
    if (txt == NULL) { SetPaused(sys, false); return; }
    json_value *root = json_parse(txt);
    if (root == NULL) { SetPaused(sys, false); free(txt); return; }

    json_value *ts = jget(root, "ts");
    if (ts == NULL || ts->type != json_integer) {
        SetPaused(sys, false);
        json_value_free(root); free(txt);
        return;
    }
    Uint64 now = NowEpochMs();
    long long tsv = (long long)ts->u.integer;
    if (tsv > (long long)now) {
        /* clock moved backwards: treat as not paused, warn once */
        if (!sys->pause_clock_warned) {
            msg_Dbg(sys->obj, "vlcgamepad: runtime/pause ts in the future "
                      "(clock skew); treating as not paused");
            sys->pause_clock_warned = true;
        }
        SetPaused(sys, false);
    } else if ((Uint64)((long long)now - tsv) < 5000u) {
        SetPaused(sys, true);
    } else {
        SetPaused(sys, false);
    }
    json_value_free(root);
    free(txt);
}

/*****************************************************************************
 * Hot reload (~1 s polling)
 *****************************************************************************/
static void ReapplyActiveSdlMapping(struct sys_t *sys)
{
    ctrl_node_t *node = sys->q_head;
    if (node == NULL) return;
    if (node->profile.sdl_mapping[0] != '\0') {
        int r = SDL_GameControllerAddMapping(node->profile.sdl_mapping);
        msg_Dbg(sys->obj, "vlcgamepad: re-applied active sdl_mapping (result %d)",
                r);
    }
}

static void UpdateReload(struct sys_t *sys)
{
    vlc_object_t *obj = sys->obj;
    if (sys->config_dir == NULL) return;

    snprintf(sys->cfg_path, sizeof(sys->cfg_path), "%s/config.json",
             sys->config_dir);
    snprintf(sys->def_path, sizeof(sys->def_path), "%s/profiles/default.json",
             sys->config_dir);
    ctrl_node_t *node = sys->q_head;
    if (node != NULL)
        snprintf(sys->guid_path, sizeof(sys->guid_path),
                 "%s/profiles/%s.json", sys->config_dir, node->guid);
    else
        sys->guid_path[0] = '\0';

    file_sig_t cfg = GetSig(sys->cfg_path);
    file_sig_t def = GetSig(sys->def_path);
    file_sig_t gud = (sys->guid_path[0] != '\0') ? GetSig(sys->guid_path)
                                                 : (file_sig_t){0};

    if (!sys->sigs_valid) {
        sys->cfg_sig = cfg; sys->def_sig = def; sys->guid_sig = gud;
        sys->sigs_valid = true;
        return;
    }

    if (!SigEq(&cfg, &sys->cfg_sig)) {
        sys->cfg_sig = cfg;
        msg_Info(obj, "vlcgamepad: config.json changed; reloading user DB");
        LoadUserDb(sys);
        ReapplyActiveSdlMapping(sys);
    }

    bool prof_changed = !SigEq(&def, &sys->def_sig) ||
                        !SigEq(&gud, &sys->guid_sig);
    if (prof_changed) {
        sys->def_sig = def; sys->guid_sig = gud;
        if (node == NULL) return;

        profile_t tmp;
        ProfileInitDefaults(&tmp, node->guid); /* tmp.loaded == false */
        /* Try the GUID file first, then default. On parse failure keep the
         * current (last-known-good) profile. */
        bool tried_guid = false;
        if (sys->guid_path[0] != '\0' && FileExists(sys->guid_path)) {
            tried_guid = true;
            char *txt = ReadFile(sys->guid_path);
            if (txt != NULL) {
                if (ParseProfile(txt, node->guid, sys->guid_path, obj, &tmp)) {
                    node->profile = tmp;
                    msg_Info(obj, "vlcgamepad: profile reloaded %s "
                              "(%d bindings)", sys->guid_path, tmp.n_bindings);
                } else {
                    msg_Warn(obj, "vlcgamepad: profile reload failed %s; "
                              "keeping previous", sys->guid_path);
                }
                free(txt);
            }
        }
        if (!tried_guid || (!tmp.loaded && FileExists(sys->def_path))) {
            /* GUID file gone or didn't produce a profile: fall back to default
             * if it exists and parses; otherwise keep previous. */
            char *txt = ReadFile(sys->def_path);
            if (txt != NULL) {
                profile_t tmp2;
                if (ParseProfile(txt, NULL, sys->def_path, obj, &tmp2)) {
                    if (!tmp.loaded) {
                        node->profile = tmp2;
                        msg_Info(obj, "vlcgamepad: profile reloaded %s "
                                  "(%d bindings)", sys->def_path, tmp2.n_bindings);
                    }
                } else {
                    msg_Warn(obj, "vlcgamepad: default reload failed %s; "
                              "keeping previous", sys->def_path);
                }
                free(txt);
            }
        }
        if (!tmp.loaded && node->profile.loaded) {
            msg_Warn(obj, "vlcgamepad: no profile file available; keeping "
                      "previous profile");
        }
    }
}

/*****************************************************************************
 * Open / Close
 *****************************************************************************/
static int Open(vlc_object_t *obj)
{
    /* Phase 1B decision (option b): when disabled, return SUCCESS with an
     * inert module (no thread), instead of VLC_EGENERIC which makes VLC log a
     * scary "initialization failed". p_sys stays NULL; Close() handles it. */
    if (!var_InheritBool(obj, "vlcgamepad-enabled")) {
        msg_Info(obj, "vlcgamepad: disabled by config, inert");
        return VLC_SUCCESS;
    }

    intf_thread_t *intf = (intf_thread_t *)obj;
    struct sys_t *sys = calloc(1, sizeof(*sys));
    if (sys == NULL)
        return VLC_ENOMEM;

    sys->obj  = obj;
    sys->intf = intf;
    sys->pl   = pl_Get(intf);
    atomic_init(&sys->stop, false);

    ConfigDirInit(sys);

    if (vlc_clone(&sys->thread, Thread, sys, VLC_THREAD_PRIORITY_LOW) != 0) {
        free(sys->config_dir);
        free(sys);
        return VLC_EGENERIC;
    }

    intf->p_sys = (intf_sys_t *)sys;
    msg_Dbg(obj, "vlcgamepad: interface opened");
    return VLC_SUCCESS;
}

static void Close(vlc_object_t *obj)
{
    intf_thread_t *intf = (intf_thread_t *)obj;
    struct sys_t *sys = (struct sys_t *)intf->p_sys;
    if (sys == NULL)
        return; /* inert module (disabled) */

    atomic_store(&sys->stop, true);
    vlc_join(sys->thread, NULL);
    free(sys->config_dir);
    free(sys);
    intf->p_sys = NULL;
    msg_Dbg(obj, "vlcgamepad: interface closed");
}

/*****************************************************************************
 * Thread
 *****************************************************************************/
static void *Thread(void *data)
{
    struct sys_t *sys = (struct sys_t *)data;
    vlc_object_t *obj = sys->obj;

    SDL_SetHint(SDL_HINT_JOYSTICK_ALLOW_BACKGROUND_EVENTS, "0");

    if (SDL_Init(SDL_INIT_GAMECONTROLLER) != 0) {
        msg_Err(obj, "vlcgamepad: SDL_Init(SDL_INIT_GAMECONTROLLER) failed: %s",
                SDL_GetError());
        return NULL;
    }

    SDL_RWops *rw = SDL_RWFromConstMem(k_gc_db, (int)k_gc_db_len);
    if (rw == NULL) {
        msg_Warn(obj, "vlcgamepad: cannot create RWops from embedded DB: %s",
                 SDL_GetError());
    } else {
        int n = SDL_GameControllerAddMappingsFromRW(rw, 1);
        if (n > 0) msg_Info(obj, "vlcgamepad: added %d mappings", n);
        else msg_Warn(obj, "vlcgamepad: added %d mappings (DB may be empty or "
                         "filtered out for this platform)", n);
    }

    LoadUserDb(sys);

    msg_Info(obj, "vlcgamepad: gamepad thread started");

    Uint64 last_pause = NowMs();
    Uint64 last_reload = NowMs();

    while (!atomic_load(&sys->stop)) {
        SDL_Event ev;
        while (SDL_PollEvent(&ev)) {
            ctrl_node_t *active = sys->q_head;

            switch (ev.type) {
                case SDL_CONTROLLERDEVICEADDED: {
                    int idx = (int)ev.cdevice.which;
                    SDL_JoystickGUID dg = SDL_JoystickGetDeviceGUID(idx);
                    char guid[GUID_LEN];
                    SDL_JoystickGetGUIDString(dg, guid, sizeof(guid));
                    if (GuidLower(guid))
                        msg_Warn(obj, "vlcgamepad: GUID had uppercase; "
                                  "normalized to %s", guid);

                    ctrl_node_t *node = calloc(1, sizeof(*node));
                    if (node == NULL) {
                        msg_Err(obj, "vlcgamepad: OOM on controller add");
                        break;
                    }
                    snprintf(node->guid, sizeof(node->guid), "%s", guid);

                    char loaded[PATH_MAX];
                    LoadProfileForGuid(sys, guid, &node->profile,
                                       loaded, sizeof(loaded));
                    if (node->profile.sdl_mapping[0] != '\0') {
                        int r = SDL_GameControllerAddMapping(node->profile.sdl_mapping);
                        msg_Info(obj, "vlcgamepad: applied profile sdl_mapping "
                                  "for %s (result %d)", guid, r);
                    }

                    SDL_GameController *gc = SDL_GameControllerOpen(idx);
                    if (gc == NULL) {
                        msg_Warn(obj, "vlcgamepad: failed to open controller "
                                 "index %d: %s", idx, SDL_GetError());
                        free(node);
                        break;
                    }
                    SDL_Joystick *joy = SDL_GameControllerGetJoystick(gc);
                    node->gc = gc;
                    node->instance_id = SDL_JoystickInstanceID(joy);
                    QueueEnqueue(sys, node);

                    const char *name = SDL_GameControllerName(gc);
                    bool became_active = (node == sys->q_head);
                    msg_Info(obj, "vlcgamepad: controller added instance=%d "
                             "name=%s%s", (int)node->instance_id,
                             name ? name : "?",
                             became_active ? " (active)" : " (queued)");
                    if (became_active)
                        ResetControllerState(sys);
                    break;
                }

                case SDL_CONTROLLERDEVICEREMOVED: {
                    SDL_JoystickID id = (SDL_JoystickID)ev.cdevice.which;
                    bool was_active = (sys->q_head != NULL &&
                                       sys->q_head->instance_id == id);
                    ctrl_node_t *node = QueueDequeue(sys, id);
                    if (node == NULL) {
                        msg_Dbg(obj, "vlcgamepad: controller removed instance=%d "
                                "(not tracked)", (int)id);
                        break;
                    }
                    if (node->gc != NULL) SDL_GameControllerClose(node->gc);
                    free(node);
                    msg_Info(obj, "vlcgamepad: controller removed instance=%d",
                             (int)id);

                    if (was_active && sys->q_head != NULL) {
                        ctrl_node_t *na = sys->q_head;
                        ResetControllerState(sys);
                        char loaded[PATH_MAX];
                        LoadProfileForGuid(sys, na->guid, &na->profile,
                                           loaded, sizeof(loaded));
                        const char *name = SDL_GameControllerName(na->gc);
                        msg_Info(obj, "vlcgamepad: active controller switched "
                                 "to instance=%d name=%s",
                                 (int)na->instance_id, name ? name : "?");
                    }
                    break;
                }

                case SDL_CONTROLLERBUTTONDOWN:
                    if (active != NULL &&
                        (SDL_JoystickID)ev.cbutton.which == active->instance_id)
                        DispatchButtonDown(sys, active, ev.cbutton.button);
                    break;

                case SDL_CONTROLLERBUTTONUP:
                    if (active != NULL &&
                        (SDL_JoystickID)ev.cbutton.which == active->instance_id)
                        DispatchButtonUp(sys, active, ev.cbutton.button);
                    break;

                case SDL_CONTROLLERAXISMOTION:
                    if (active != NULL &&
                        (SDL_JoystickID)ev.caxis.which == active->instance_id)
                        DispatchAxis(sys, active, ev.caxis.axis, ev.caxis.value);
                    break;

                default: break;
            }
        }

        Uint64 now = NowMs();
        if (now - last_pause >= 500)  { UpdatePause(sys);    last_pause = now; }
        if (now - last_reload >= 1000) { UpdateReload(sys);  last_reload = now; }
        RepeatProcess(sys);

        SDL_Delay(10);
    }

    FreeQueue(sys);
    SDL_Quit();
    msg_Info(obj, "vlcgamepad: gamepad thread stopped");
    return NULL;
}