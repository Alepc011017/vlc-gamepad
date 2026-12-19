/*
 * smoke_json.c — Phase 0 smoke test for the vendored JSON parser.
 *
 * Verifies that:
 *   1. tests/profile_example.json parses and has the expected shape
 *      (schema_version == 1, name present, bindings is an array of 12,
 *       first binding input == "a" and action == "play_pause").
 *   2. An invalid JSON string ("this is not json") makes json_parse()
 *      return NULL.
 *
 * Exit status: 0 on success, 1 on any failure (message on stderr).
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "json.h"

/* Read the whole file into a NUL-terminated buffer. Caller frees. */
static char *read_file(const char *path, size_t *out_len)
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
    if (out_len != NULL)
        *out_len = n;
    return buf;
}

static json_value *object_get(const json_value *obj, const char *name)
{
    if (obj == NULL || obj->type != json_object)
        return NULL;
    for (unsigned int i = 0; i < obj->u.object.length; i++) {
        if (strcmp(obj->u.object.values[i].name, name) == 0)
            return obj->u.object.values[i].value;
    }
    return NULL;
}

static const char *type_name(json_type t)
{
    switch (t) {
        case json_none:    return "none";
        case json_object:  return "object";
        case json_array:   return "array";
        case json_integer: return "integer";
        case json_double:  return "double";
        case json_string:  return "string";
        case json_boolean: return "boolean";
        case json_null:    return "null";
        default:           return "?";
    }
}

#define CHECK(cond, ...) do { \
    if (!(cond)) { \
        fprintf(stderr, "FAIL: "); \
        fprintf(stderr, __VA_ARGS__); \
        fprintf(stderr, "\n"); \
        rc = 1; \
        goto cleanup; \
    } \
} while (0)

int main(int argc, char **argv)
{
    const char *profile_path = (argc > 1) ? argv[1] : "tests/profile_example.json";
    int rc = 0;
    char *buf = NULL;
    json_value *root = NULL;

    /* ---- Test 1: parse the example profile ---------------------------- */
    buf = read_file(profile_path, NULL);
    CHECK(buf != NULL, "cannot read profile file: %s", profile_path);

    root = json_parse(buf);
    CHECK(root != NULL, "json_parse returned NULL for valid profile");
    CHECK(root->type == json_object, "root is not an object (got %s)",
          type_name(root->type));

    /* schema_version == 1 */
    json_value *sv = object_get(root, "schema_version");
    CHECK(sv != NULL, "missing schema_version");
    CHECK(sv->type == json_integer, "schema_version is not an integer (got %s)",
          type_name(sv->type));
    CHECK(sv->u.integer == 1, "schema_version != 1 (got %lld)",
          (long long)sv->u.integer);

    /* name present and a string */
    json_value *name = object_get(root, "name");
    CHECK(name != NULL, "missing name");
    CHECK(name->type == json_string, "name is not a string (got %s)",
          type_name(name->type));
    CHECK(name->u.string.ptr != NULL && name->u.string.length > 0,
          "name is empty");

    /* bindings is an array of 12 */
    json_value *bindings = object_get(root, "bindings");
    CHECK(bindings != NULL, "missing bindings");
    CHECK(bindings->type == json_array, "bindings is not an array (got %s)",
          type_name(bindings->type));
    CHECK(bindings->u.array.length == 12, "bindings length != 12 (got %u)",
          bindings->u.array.length);

    /* first binding: input == "a", action == "play_pause" */
    if (bindings->u.array.length > 0) {
        json_value *b0 = bindings->u.array.values[0];
        CHECK(b0 != NULL && b0->type == json_object,
              "first binding is not an object");
        json_value *in = object_get(b0, "input");
        json_value *ac = object_get(b0, "action");
        CHECK(in != NULL && in->type == json_string,
              "first binding input missing/not string");
        CHECK(ac != NULL && ac->type == json_string,
              "first binding action missing/not string");
        CHECK(strcmp(in->u.string.ptr, "a") == 0,
              "first binding input != \"a\" (got \"%s\")", in->u.string.ptr);
        CHECK(strcmp(ac->u.string.ptr, "play_pause") == 0,
              "first binding action != \"play_pause\" (got \"%s\")",
              ac->u.string.ptr);
    }

    /* ---- Test 2: invalid JSON returns NULL ---------------------------- */
    json_value *bad_root = json_parse("this is not json");
    CHECK(bad_root == NULL,
          "json_parse did not return NULL for invalid input");
    if (bad_root != NULL)
        json_value_free(bad_root);

    printf("smoke_json: all checks passed\n");

cleanup:
    if (root != NULL)
        json_value_free(root);
    if (buf != NULL)
        free(buf);
    return rc;
}