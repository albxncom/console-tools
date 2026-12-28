/*
 * ds-saves.c — back up the TWiLight Menu++ DS saves (Checkpoint script, 3DS)
 *
 * Uploads every file of the DS save folder, one by one, to the WebDAV server the
 * bundled "webdav" script is set up for:
 *
 *   <base URL>/Checkpoint/3ds-twilight/<YYYYMMDD-HHMMSS>/
 *
 * Until every file is there and its size checked, that folder's name ends in
 * "-incomplete". A run first removes such folders that earlier runs, cancelled
 * or failed, left behind; it deletes nothing else on the server.
 *
 * One way only: the saves and the login (config/webdav.vault) are read, never
 * written. Setup and restoring by hand: README.md next to this file.
 *
 * The vault, login and WebDAV functions are adapted from Checkpoint's
 * scripts/common/universal/webdav.c (v5.3.0), Copyright (C) 2017-2026 Bernardo
 * Giordano, FlagBrew. GPL-3.0, see LICENSE.
 */

#include <checkpoint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

/* The folder to back up: "saves" beside the DS ROMs. Change it here. */
#define SAVES_DIR "/roms/nds/saves"

/* The folder on the server, beside the bundled script's "3ds" and "switch". */
#define SERVER_DIR "3ds-twilight"

#define PROPFIND_BODY "<?xml version=\"1.0\" encoding=\"utf-8\"?><propfind xmlns=\"DAV:\"><prop><getcontentlength/></prop></propfind>"

#define URLN    512 /* the base URL, as the bundled script stores it */
#define USERN   128
#define PWN     128
#define AUTHN   512 /* "Authorization: Basic " + base64(user:password) */
#define HEADN   640 /* g_auth plus the headers of one request */
#define URLBUFN 640 /* the base URL plus the fixed folders and the run's folder */
#define MOVEHN  1280 /* g_auth plus a URL */
#define PATHN   512
#define PASSN   65
#define MSGN    256
#define SHOWN   45 /* characters of a file name on the screen */
#define ROWMAX  3  /* failures in a row that end the run */

char g_base[URLN]; /* never a trailing '/' */
char g_user[USERN];
char g_pw[PWN];
char g_auth[AUTHN];
char g_vault[PATHN]; /* <root>/config/webdav.vault */

int g_total;         /* files to upload */
int g_tried;         /* files begun */
int g_sent;          /* files uploaded and checked */
int g_bytes;         /* their size */
int g_row;           /* failures in a row */
char g_why[MSGN];    /* the first failure, for the dialog */

/* ---- helpers ------------------------------------------------------------ */

/* Every failure ends here: one line for the log, one dialog for the user. */
void fail(char* line, char* dialog)
{
    progress_clear();
    script_log(line);
    gui_message(dialog);
}

/* Runs its arguments in order, as one statement. Holding B ends the script at
 * its NEXT statement, so an fclose() on a line of its own may never run: a file
 * is opened and closed inside one call of this. The arguments may use API
 * functions only, never one of this script, whose body would be that next
 * statement. After a false && picoc skips the calls but not the assignments:
 * `x = call()` there sets x to 0. */
void in_order(int a, int b)
{
}

/* Size of an SD file in bytes, -1 if it cannot be opened as a file. */
int file_size(char* path)
{
    FILE* f = NULL;
    int n   = 0;
    in_order((f = fopen(path, "rb")) != NULL && fseek(f, 0, SEEK_END) == 0 && (n = ftell(f)) >= 0, f != NULL && fclose(f) == 0);
    if (f == NULL) {
        return -1;
    }
    return n;
}

/* Files below `dir`, subfolders included. A file or an empty folder lists as
 * nothing; only the file can be opened. */
int count_files(char* dir)
{
    struct directory* d = read_directory(dir);
    int n               = 0;
    int i;
    for (i = 0; i < d->count; i++) {
        int below = count_files(d->files[i]);
        if (below > 0) {
            n = n + below;
        }
        else if (file_size(d->files[i]) >= 0) {
            n = n + 1;
        }
    }
    delete_directory(d);
    return n;
}

/* The file's name for the screen: without ".sav", and cut to SHOWN characters
 * ending in "..." when it is longer. `dst` needs 4 * SHOWN + 1 bytes. */
void short_name(char* path, char* dst)
{
    char* name = strrchr(path, '/') + 1;
    int len    = strlen(name);
    int chars  = 0;
    int keep   = 0; /* bytes of the first SHOWN - 3 characters */
    int i;
    if (len > 4 && strcmp(name + len - 4, ".sav") == 0) {
        len = len - 4;
    }
    for (i = 0; i < len && chars <= SHOWN; i++) {
        if ((name[i] & 0xC0) != 0x80) { /* not inside a UTF-8 character */
            if (chars == SHOWN - 3) {
                keep = i;
            }
            chars = chars + 1;
        }
    }
    if (chars > SHOWN) {
        strncpy(dst, name, keep);
        strcpy(dst + keep, "...");
    }
    else {
        strncpy(dst, name, len);
        dst[len] = '\0';
    }
}

/* Copy string member `key` of `o` into dest[size], "" when it is missing. */
void jget(struct JSON* o, char* key, char* dest, int size)
{
    dest[0] = '\0';
    if (!json_is_object(o) || !json_object_contains(o, key)) {
        return;
    }
    struct JSON* e = json_object_element(o, key);
    if (!json_is_string(e)) {
        return;
    }
    char* s = json_get_string(e);
    strncpy(dest, s, size - 1);
    dest[size - 1] = '\0';
    free(s);
}

/* base64 of `src` into dst[size]; HTTP Basic needs it and the API has none. */
void b64_encode(char* src, char* dst, int size)
{
    char* tbl = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    int n     = strlen(src);
    int i     = 0;
    int j     = 0;
    while (i < n && j + 4 < size) {
        int b0 = src[i] & 0xFF;
        int b1 = 0;
        int b2 = 0;
        if (i + 1 < n) {
            b1 = src[i + 1] & 0xFF;
        }
        if (i + 2 < n) {
            b2 = src[i + 2] & 0xFF;
        }
        dst[j]     = tbl[(b0 >> 2) & 0x3F];
        dst[j + 1] = tbl[((b0 << 4) | (b1 >> 4)) & 0x3F];
        dst[j + 2] = '=';
        dst[j + 3] = '=';
        if (i + 1 < n) {
            dst[j + 2] = tbl[((b1 << 2) | (b2 >> 6)) & 0x3F];
        }
        if (i + 2 < n) {
            dst[j + 3] = tbl[b2 & 0x3F];
        }
        i = i + 3;
        j = j + 4;
    }
    dst[j] = '\0';
}

/* ---- login -------------------------------------------------------------- */

/* device_unseal's result code in words. `dst` needs MSGN bytes. */
void seal_error_text(int rc, char* dst)
{
    if (rc == -5) {
        strcpy(dst, "Wrong passphrase, or this vault was\nsealed on a different console.");
    }
    else if (rc == -4) {
        strcpy(dst, "This console would not give up a key\nand the vault has no passphrase.");
    }
    else if (rc == -2) {
        strcpy(dst, "This vault was written by a newer\nversion of Checkpoint.");
    }
    else if (rc == -3) {
        strcpy(dst, "Out of memory.");
    }
    else {
        sprintf(dst, "The vault could not be read (%d).", rc);
    }
}

/* Read the bundled script's vault into g_base / g_user / g_pw. Its passphrase,
 * if it has one, is asked for up to three times. 1 on success; on 0 the user
 * has been told why. */
int vault_read(void)
{
    char line[MSGN];
    char msg[MSGN];
    int size = file_size(g_vault);
    if (size <= 0) {
        fail("failed: no webdav.vault", "No WebDAV server is set up yet.\nRun the \"webdav\" script once, then\nrun this one again.");
        return 0;
    }
    char* raw = malloc(size);
    FILE* f   = NULL;
    int got   = 0;
    in_order(raw != NULL && (f = fopen(g_vault, "rb")) != NULL && (got = fread(raw, 1, size, f)) > 0, f != NULL && fclose(f) == 0);
    if (got != size) {
        fail("failed: webdav.vault could not be read", "config/webdav.vault could not be read.");
        return 0;
    }

    int needs = seal_needs_passphrase(raw, got);
    if (needs < 0) {
        fail("failed: webdav.vault is not a sealed file", "config/webdav.vault is damaged.\nDelete it and run the \"webdav\" script\nto set the server up again.");
        return 0;
    }

    char pass[PASSN];
    char* json = NULL;
    int jn     = 0;
    int rc     = -5;
    int tries  = 0;
    while (tries < 3) {
        pass[0] = '\0';
        if (needs == 1) {
            gui_keyboard(pass, "WebDAV passphrase", PASSN);
            if (pass[0] == '\0') {
                script_log("cancelled at the passphrase prompt");
                return 0;
            }
        }
        gui_status("Opening the credential vault...");
        rc    = device_unseal(raw, got, pass, &json, &jn);
        tries = tries + 1;
        /* only a rejected passphrase is worth another try */
        if (rc != -5 || needs != 1 || tries == 3) {
            break;
        }
        gui_message("That passphrase did not open the vault.\nTry again.");
    }
    free(raw);
    if (rc != 0) {
        sprintf(line, "failed: device_unseal (%d)", rc);
        seal_error_text(rc, msg);
        fail(line, msg);
        return 0;
    }

    struct JSON* v = json_new();
    json_parse(v, json);
    free(json);
    jget(v, "url", g_base, URLN);
    jget(v, "user", g_user, USERN);
    jget(v, "password", g_pw, PWN);
    json_delete(v);

    int n = strlen(g_base);
    while (n > 0 && (g_base[n - 1] == '/' || g_base[n - 1] == ' ')) {
        n         = n - 1;
        g_base[n] = '\0';
    }
    if (strncmp(g_base, "http://", 7) != 0 && strncmp(g_base, "https://", 8) != 0) {
        fail("failed: the vault holds no http(s) url", "The vault opened but has no usable\nserver URL. Set the server up again in\nthe \"webdav\" script.");
        return 0;
    }
    return 1;
}

void build_auth(void)
{
    char pair[USERN + PWN];
    char enc[AUTHN];
    sprintf(pair, "%s:%s", g_user, g_pw);
    b64_encode(pair, enc, AUTHN);
    snprintf(g_auth, AUTHN, "Authorization: Basic %s", enc);
}

/* ---- webdav ------------------------------------------------------------- */

/* The likely cause of a request that failed with the HTTP status (or the API's
 * negative code) `st`, for the dialog. `msg` needs MSGN bytes. */
void status_text(int st, char* msg)
{
    if (st == 401) {
        strcpy(msg, "The server refused the username or\npassword (401).");
    }
    else if (st == 403) {
        strcpy(msg, "The server accepted the login but\nforbade the request (403).");
    }
    else if (st == 413) {
        strcpy(msg, "The server does not take a file this\nlarge (413).");
    }
    else if (st == 301 || st == 302 || st == 307 || st == 308) {
        strcpy(msg, "The server redirected the request.\nSet the address it redirects to in the\n\"webdav\" script.");
    }
    else if (st == 507) {
        strcpy(msg, "The server is out of space (507).");
    }
    else if (st < -99) {
        sprintf(msg, "The server could not be reached\n(transfer error %d). Check Wi-Fi and\nthe address.", st);
    }
    else if (st < 0) {
        sprintf(msg, "The request could not be made (%d).", st);
    }
    else {
        sprintf(msg, "The server answered HTTP %d.", st);
    }
}

/* Report a failed request that ends the run before the first upload. */
void dav_fail(char* what, int st)
{
    char line[MSGN];
    char msg[MSGN];
    status_text(st, msg);
    sprintf(line, "failed: %s (HTTP status %d)", what, st);
    fail(line, msg);
}

/* Send a request without a body and return its status. */
int dav_simple(char* method, char* url, char* headers)
{
    char* out = NULL;
    int n     = 0;
    int st    = web_request(method, url, headers, "", 0, &out, &n, NULL);
    if (out != NULL) {
        free(out);
    }
    return st;
}

/* Make sure the folder `url`, which ends in '/', exists. 405: it does already. */
int dav_mkcol(char* url)
{
    int st = dav_simple("MKCOL", url, g_auth);
    if (st == 201 || st == 405 || st == 200 || st == 204) {
        return 1;
    }
    dav_fail("MKCOL", st);
    return 0;
}

/* PROPFIND the file at `url`. Returns the status, 404 when there is no such
 * file; *size becomes its size on the server, -1 when the answer has none. */
int dav_size(char* url, int* size)
{
    char h[HEADN];
    sprintf(h, "%s\nDepth: 0\nContent-Type: application/xml; charset=utf-8", g_auth);
    char* out  = NULL;
    int n      = 0;
    char* body = PROPFIND_BODY;
    int st     = web_request("PROPFIND", url, h, body, strlen(body), &out, &n, NULL);
    size[0]    = -1;
    if (out == NULL) {
        return st;
    }
    /* the namespace prefix is the server's choice, so only the name is matched */
    char* p = strstr(out, "getcontentlength");
    if (p != NULL) {
        p = strstr(p, ">");
    }
    if (p != NULL) {
        int i = 1;
        while (p[i] >= '0' && p[i] <= '9') {
            if (size[0] < 0) {
                size[0] = 0;
            }
            size[0] = size[0] * 10 + (p[i] - '0');
            i       = i + 1;
        }
    }
    free(out);
    return st;
}

/* ---- the backup --------------------------------------------------------- */

/* The current time as "YYYYMMDD-HHMMSS" into dst[size]. */
void time_stamp(char* dst, int size)
{
    /* picoc hands localtime a pointer to 32-bit ints; where the C library's
     * time_t has 64 bits it reads the zero beside it as the upper half */
    int now[2];
    now[0] = time(NULL);
    now[1] = 0;
    strftime(dst, size, "%Y%m%d-%H%M%S", localtime(now));
}

/* 1 when `s` begins with a run's name, "YYYYMMDD-HHMMSS". */
int is_stamp(char* s)
{
    int i;
    for (i = 0; i < 15; i++) {
        if (i == 8) {
            if (s[i] != '-') {
                return 0;
            }
        }
        else if (s[i] < '0' || s[i] > '9') {
            return 0;
        }
    }
    return 1;
}

/* Remove the folders "<stamp>-incomplete/" that earlier runs left behind. The
 * backup goes on without this, so a failure is only one line on the screen.
 * The whole listing is in `out`: web_request answers -2 when it does not fit in
 * memory, never a part of it. */
void remove_unfinished(void)
{
    char h[HEADN];
    char url[URLBUFN];
    char line[MSGN];
    char parent[32];
    char stamp[24];
    char* out  = NULL;
    int n      = 0;
    char* body = PROPFIND_BODY;
    sprintf(h, "%s\nDepth: 1\nContent-Type: application/xml; charset=utf-8", g_auth);
    sprintf(url, "%s/Checkpoint/%s/", g_base, SERVER_DIR);
    int st = web_request("PROPFIND", url, h, body, strlen(body), &out, &n, NULL);
    if (st != 207 || out == NULL) {
        sprintf(line, "could not look for unfinished runs (HTTP status %d)", st);
        script_log(line);
        return;
    }
    sprintf(parent, "/%s/", SERVER_DIR);
    char* p = strstr(out, parent);
    while (p != NULL) {
        p = p + strlen(parent);
        if (is_stamp(p)) {
            /* the '/' says it is a folder, the '<' that the address ends here */
            if (strncmp(p + 15, "-incomplete/<", 13) == 0) {
                strncpy(stamp, p, 15);
                stamp[15] = '\0';
                /* never the address from the answer, only one made here */
                sprintf(url, "%s/Checkpoint/%s/%s-incomplete/", g_base, SERVER_DIR, stamp);
                st = dav_simple("DELETE", url, g_auth);
                if (st == 204 || st == 200) {
                    sprintf(line, "removed unfinished run %s", stamp);
                }
                else {
                    sprintf(line, "could not remove unfinished run %s (HTTP status %d)", stamp, st);
                }
                script_log(line);
            }
        }
        p = strstr(p, parent);
    }
    free(out);
}

/* Create the folders on the server. `stamp` (24 bytes) becomes the name of this
 * run, `url` (URLBUFN) its new, empty "<stamp>-incomplete/". */
int pick_target(char* stamp, char* url)
{
    int size;
    int st;
    int tries;

    sprintf(url, "%s/Checkpoint/", g_base);
    if (!dav_mkcol(url)) {
        return 0;
    }
    sprintf(url, "%s/Checkpoint/%s/", g_base, SERVER_DIR);
    if (!dav_mkcol(url)) {
        return 0;
    }
    /* before this run has a folder, so its own is never in the list */
    remove_unfinished();
    for (tries = 0; tries < 5; tries++) {
        time_stamp(stamp, 24);
        sprintf(url, "%s/Checkpoint/%s/%s/", g_base, SERVER_DIR, stamp);
        st = dav_size(url, &size);
        if (st != 404 && st != 207) {
            dav_fail("PROPFIND before the upload", st);
            return 0;
        }
        if (st == 404) {
            sprintf(url, "%s/Checkpoint/%s/%s-incomplete/", g_base, SERVER_DIR, stamp);
            st = dav_simple("MKCOL", url, g_auth);
            if (st == 201) {
                return 1;
            }
            if (st != 405) {
                dav_fail("MKCOL", st);
                return 0;
            }
        }
        sleep(1); /* taken: the next second has another name */
    }
    fail("failed: no free folder name on the server", "The server already has a backup with\nthis date and time. Check the console's\nclock.");
    return 0;
}

/* `url` (ends in '/') + the percent-encoded name of the file or folder `path` +
 * `tail`, malloc'd; NULL when that fails. */
char* child_url(char* url, char* path, char* tail)
{
    char* enc = url_encode(strrchr(path, '/') + 1);
    char* u   = NULL;
    if (enc == NULL) {
        return NULL;
    }
    if (strlen(enc) > 0) {
        u = malloc(strlen(url) + strlen(enc) + strlen(tail) + 1);
    }
    if (u != NULL) {
        sprintf(u, "%s%s%s", url, enc, tail);
    }
    free(enc);
    return u;
}

/* One failed file or folder: a line in the log, and the first one's cause for
 * the dialog at the end. The run goes on, see ROWMAX. */
void note_failure(char* what, int st, char* path, char* why)
{
    char line[MSGN];
    snprintf(line, MSGN, "failed: %s (HTTP status %d): %s", what, st, strrchr(path, '/') + 1);
    script_log(line);
    g_row = g_row + 1;
    if (g_why[0] == '\0') {
        strcpy(g_why, why);
    }
}

/* PUT the file `path` to `url` and compare its size there with `size`. */
void upload_file(char* path, char* url, int size)
{
    char h[HEADN];
    char msg[MSGN];
    char what[64];
    char* out  = NULL;
    int n      = 0;
    int remote = -1;
    int st;

    sprintf(h, "%s\nContent-Type: application/octet-stream", g_auth);
    st = web_upload_file("PUT", url, h, path, &out, &n, NULL);
    if (out != NULL) {
        free(out);
    }
    if (st != 200 && st != 201 && st != 204) {
        status_text(st, msg);
        note_failure("upload", st, path, msg);
        return;
    }
    st = dav_size(url, &remote);
    if (st != 207) {
        status_text(st, msg);
        note_failure("PROPFIND after the upload", st, path, msg);
        return;
    }
    if (remote != size) {
        sprintf(what, "%d bytes on the server, %d here", remote, size);
        note_failure(what, st, path, "The size on the server does not match.");
        return;
    }
    g_row   = 0;
    g_sent  = g_sent + 1;
    g_bytes = g_bytes + size;
}

/* Upload everything below `dir` into the server folder `url`, which exists and
 * ends in '/'. Empty folders are left out. */
void upload_dir(char* dir, char* url)
{
    struct directory* d = read_directory(dir);
    char name[4 * SHOWN + 1];
    int i;
    for (i = 0; i < d->count && g_row < ROWMAX; i++) {
        char* path  = d->files[i];
        char* child = NULL;
        int size    = -1;
        int st      = 0;
        if (count_files(path) > 0) {
            child = child_url(url, path, "/");
            if (child != NULL) {
                st = dav_simple("MKCOL", child, g_auth);
            }
            if (st == 201) {
                upload_dir(path, child);
            }
            else {
                note_failure("MKCOL", st, path, "A folder could not be created on the\nserver.");
            }
        }
        else {
            size = file_size(path);
        }
        if (size >= 0) {
            g_tried = g_tried + 1;
            short_name(path, name);
            printf("%d/%d %s\n", g_tried, g_total, name);
            progress_label(0, name);
            child = child_url(url, path, "");
            if (child != NULL) {
                upload_file(path, child, size);
            }
            else {
                note_failure("no memory for the URL", 0, path, "Out of memory.");
            }
            progress_set(0, g_tried);
        }
        if (child != NULL) {
            free(child);
        }
    }
    delete_directory(d);
}

/* Rename the run's folder `url` to its final name, which marks it complete. */
int dav_finish(char* url, char* stamp)
{
    char h[MOVEHN];
    sprintf(h, "%s\nOverwrite: F\nDestination: %s/Checkpoint/%s/%s/", g_auth, g_base, SERVER_DIR, stamp);
    return dav_simple("MOVE", url, h);
}

int main(int argc, char** argv)
{
    char stamp[24];
    char url[URLBUFN];
    char line[MSGN];
    char msg[2 * MSGN];

    char* root = app_root();
    sprintf(g_vault, "%s/config/webdav.vault", root);
    int on_switch = strstr(root, "/switch") != NULL;
    free(root);
    if (on_switch) {
        fail("failed: not a 3DS", "This script is for the 3DS.");
        return 1;
    }

    gui_status("Counting the saves...");
    g_total = count_files(SAVES_DIR);
    if (g_total == 0) {
        sprintf(line, "failed: no files in %s", SAVES_DIR);
        sprintf(msg, "No saves found in\n%s", SAVES_DIR);
        fail(line, msg);
        return 1;
    }

    if (!vault_read()) {
        return 1;
    }
    build_auth();

    gui_status("Preparing the server folder...");
    if (!pick_target(stamp, url)) {
        return 1;
    }

    gui_status("Uploading the saves...");
    progress_begin(0, "", g_total);
    upload_dir(SAVES_DIR, url);
    if (g_sent != g_total) {
        if (g_why[0] == '\0') {
            strcpy(g_why, "Not every save could be read.");
        }
        sprintf(line, "failed: %d of %d files uploaded, %s/%s-incomplete", g_sent, g_total, SERVER_DIR, stamp);
        sprintf(msg, "Only %d of %d files were uploaded.\n%s\n\n%s-incomplete", g_sent, g_total, g_why, stamp);
        fail(line, msg);
        return 1;
    }

    gui_status("Marking the backup complete...");
    int st = dav_finish(url, stamp);
    if (st != 201 && st != 204 && st != 200) {
        sprintf(line, "failed: all %d files uploaded, but MOVE (HTTP status %d), %s/%s-incomplete", g_total, st, SERVER_DIR, stamp);
        sprintf(msg, "All %d files are on the server, but\ntheir folder could not be renamed (%d).\nIt is still called\n%s-incomplete", g_total, st, stamp);
        fail(line, msg);
        return 1;
    }

    progress_clear();
    sprintf(line, "ok: %d files, %d bytes, %s/%s", g_total, g_bytes, SERVER_DIR, stamp);
    script_log(line);
    sprintf(msg, "Done. %d files, %d KB.\n\n%s/%s", g_total, g_bytes / 1024, SERVER_DIR, stamp);
    gui_message(msg);
    return 0;
}
