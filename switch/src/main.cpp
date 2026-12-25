/* NgpCraft for Nintendo Switch homebrew -- a small native shell, no RetroArch.
 *
 * The emulation, the save format, the save states, the silicon cart timing and the
 * Metal Slug 2nd Mission fingerprint all live in ../libretro/libretro/libretro.cpp,
 * which this program links IN SOURCE and drives through the plain libretro calls.
 * This file is only the front end, laid out like the desktop shell (ngpc_shell.py):
 * a left rail, a library of cover cards with auto-rendered thumbnails, favourites,
 * play counts and play time, the same dark palette (ngpc_theme.DARK).
 *
 * SD card layout (created on first launch):
 *   sdmc:/switch/ngpcraft/roms/        your .ngp / .ngc / .npc files
 *   sdmc:/switch/ngpcraft/saves/       cartridge saves (.srm, same format as the libretro core)
 *   sdmc:/switch/ngpcraft/states/      save states (.st1 .. .st5)
 *   sdmc:/switch/ngpcraft/thumbnails/  auto-rendered covers (a cache: delete freely)
 *   sdmc:/switch/ngpcraft/covers/      covers YOU chose: <rom name>.png/.jpg -- they win
 *   sdmc:/switch/ngpcraft/             optional bios.bin, settings.ini, library.tsv, log
 */
#include <switch.h>
#include <SDL.h>
#include <SDL_image.h>
#include <SDL_ttf.h>

#include "libretro.h"
#include "ngpc_core.h"
#include "bios_hle_data.hpp"
#include "lang_data.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <dirent.h>
#include <exception>
#include <malloc.h>
#include <map>
#include <new>
#include <unordered_map>
#include <mutex>
#include <set>
#include <string>
#include <sys/stat.h>
#include <vector>
#ifdef __SWITCH__
#include <arpa/inet.h>
extern "C" char *fake_heap_start, *fake_heap_end;   // newlib's heap, set up by libnx
#endif

namespace {

constexpr const char* kVersion  = "0.1";
#ifndef NGPCRAFT_ROOT
#define NGPCRAFT_ROOT "sdmc:/switch/ngpcraft"
#endif
constexpr const char* kBaseDir  = NGPCRAFT_ROOT;
constexpr const char* kRomDir   = NGPCRAFT_ROOT "/roms";
constexpr const char* kSaveDir  = NGPCRAFT_ROOT "/saves";
constexpr const char* kStateDir = NGPCRAFT_ROOT "/states";
constexpr const char* kThumbDir = NGPCRAFT_ROOT "/thumbnails";
constexpr const char* kCoverDir = NGPCRAFT_ROOT "/covers";
constexpr const char* kSettings = NGPCRAFT_ROOT "/settings.ini";
constexpr const char* kLibrary  = NGPCRAFT_ROOT "/library.tsv";
constexpr const char* kLogFile  = NGPCRAFT_ROOT "/ngpcraft.log";
constexpr const char* kPrevLog  = NGPCRAFT_ROOT "/ngpcraft.previous.log";   // the run before
/* The libretro core's "system directory": a folder this program OWNS. The BIOS the player
 * picked (any name, anywhere on the card) is copied in as ngpc_bios.bin, the first name the
 * core looks for -- so no file of the player's is ever renamed or overwritten. */
constexpr const char* kSysDir   = NGPCRAFT_ROOT "/system";
constexpr const char* kCoreBios = NGPCRAFT_ROOT "/system/ngpc_bios.bin";
constexpr const char* kLinkCfg  = NGPCRAFT_ROOT "/system/ngpcraft_link.cfg";
#ifndef NGPCRAFT_BROWSE_ROOT
#define NGPCRAFT_BROWSE_ROOT "sdmc:/"
#endif
constexpr const char* kBrowseRoot = NGPCRAFT_BROWSE_ROOT;
constexpr const char* kCellFile = NGPCRAFT_ROOT "/console.bin";   // the console's coin cell
// Looked for beside the program when no BIOS was picked: the libretro core's own names.
constexpr const char* kBiosNames[] = {"ngpc_bios.bin", "ngpc-bios.bin", "bios.bin"};
constexpr uint16_t kLinkPort = 7788;   // the desktop's port: Switch and PC cross-play

constexpr int kScreenW = 1280;
constexpr int kScreenH = 720;
constexpr int kGameW = NGPC_SCREEN_W;
constexpr int kGameH = NGPC_SCREEN_H;
constexpr int kSampleRate = 44100;
constexpr int kBytesPerFrameAudio = 736 * 4;     // one NGPC frame of stereo s16
constexpr int kSlots = 5;
constexpr double kFps = 6144000.0 / (515.0 * 199.0);

// Same render recipe as the desktop's ThumbWorker (ngpc_shell.py, THUMB_VERSION 5).
constexpr int kThumbVersion = 5;
constexpr int kThumbFrames[] = {360, 600, 840, 1120, 1500, 1900};
constexpr int kThumbGoodEnough = 22;
constexpr int kThumbBlankScore = 2;

// ---------------------------------------------------------------- palette (ngpc_theme.DARK) --
struct Rgb { Uint8 r, g, b; };
constexpr Rgb kText{0xe7, 0xe9, 0xee}, kTextDim{0x8b, 0x93, 0xa3}, kTextStrong{0xff, 0xff, 0xff},
    kPlaceholder{0x2c, 0x31, 0x3c}, kBgWindow{0x15, 0x17, 0x1c}, kBgRail{0x10, 0x12, 0x16},
    kBgGhost{0x21, 0x25, 0x2e}, kBgCard{0x1b, 0x1e, 0x25}, kBgCardHover{0x20, 0x24, 0x2d},
    kBorderCard{0x26, 0x2b, 0x34}, kAccent{0x4a, 0xa3, 0xff}, kAccentSoft{0x1a, 0x2c, 0x40},
    kOnAccent{0x06, 0x12, 0x1f}, kFavOn{0xff, 0xcc, 0x55}, kFavOff{0x5a, 0x62, 0x70},
    kBgArt{0x0c, 0x0e, 0x12}, kBgMenu{0x19, 0x1d, 0x25};
SDL_Color col(Rgb c, Uint8 a = 255) { return SDL_Color{c.r, c.g, c.b, a}; }

// ---------------------------------------------------------------- texts --
/* French and English are written in the code: T(fr, en). Japanese, Portuguese and both
 * Chinese come from switch/lang/<code>.json, embedded at build time and keyed on the
 * ENGLISH text; an entry that is missing falls back to English. The same languages as the
 * PC version's lang/ folder. Auto follows the Switch's system language. */
enum Lang { LangFr, LangEn, LangJa, LangPt, LangZhHans, LangZhHant, LangCount };
const char* const kLangCodes[LangCount] = {"fr", "en", "ja", "pt_PT", "zh_CN", "zh_TW"};
const char* const kLangNames[LangCount] = {"Français", "English", "日本語", "Português", "简体中文", "繁體中文"};
int g_lang = LangEn;
int g_system_lang = LangEn;
std::map<std::string, std::string> g_tr[LangCount];                 // English -> translation
std::unordered_map<const char*, const char*> g_tr_fast[LangCount];  // by the literal's address

const char* T(const char* fr, const char* en) {
    if (g_lang == LangFr) return fr;
    if (g_lang == LangEn) return en;
    auto& fast = g_tr_fast[g_lang];
    const auto hit = fast.find(en);
    if (hit != fast.end()) return hit->second;
    const auto full = g_tr[g_lang].find(en);
    const char* out = full != g_tr[g_lang].end() ? full->second.c_str() : en;
    fast.emplace(en, out);
    return out;
}

/* Symbols used in the UI, checked against the font at start-up: the Switch's shared font
 * is not a desktop font, and a missing glyph would print as an empty box. */
struct Symbols {
    std::string lt = "‹", gt = "›", ellipsis = "…", times = "×", dot = "·";
} g_sym;

// ---------------------------------------------------------------- log --
FILE* g_log = nullptr;
std::mutex g_log_mx;
void log_line(const char* fmt, ...) {
    std::lock_guard<std::mutex> lock(g_log_mx);
    if (!g_log) return;
    va_list ap;
    va_start(ap, fmt);
    std::vfprintf(g_log, fmt, ap);
    va_end(ap);
    std::fflush(g_log);
}
void toast(const std::string& text);

/* Heap in use / heap there is: from the album, a homebrew only gets a part of the RAM. */
void log_memory(const char* where) {
#ifdef __SWITCH__
    const struct mallinfo mi = mallinfo();
    log_line("memory %s: %.1f MiB used of %.1f\n", where, static_cast<size_t>(mi.uordblks) / 1048576.0,
             (fake_heap_end - fake_heap_start) / 1048576.0);
#else
    log_line("memory %s\n", where);
#endif
}

void log_current_exception(const char* where) {
    try { throw; }
    catch (const std::exception& e) { log_line("EXCEPTION in %s: %s\n", where, e.what()); }
    catch (...) { log_line("EXCEPTION in %s: unknown type\n", where); }
    log_memory("at the exception");
}

/* Last words of an error nothing caught: it reaches the log before abort(). */
void on_terminate() {
    if (std::current_exception()) log_current_exception("terminate");
    else log_line("TERMINATE without an exception\n");
    std::abort();
}

// ---------------------------------------------------------------- translation files --
unsigned hex4(const char* p) {
    unsigned v = 0;
    for (int i = 0; i < 4; ++i) {
        const char c = p[i];
        v = v * 16 + (c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10
                      : c >= 'A' && c <= 'F' ? c - 'A' + 10 : 0);
        if (!c) return 0;
    }
    return v;
}

void append_utf8(std::string& s, unsigned cp) {
    if (cp < 0x80) s += static_cast<char>(cp);
    else if (cp < 0x800) { s += static_cast<char>(0xC0 | cp >> 6); s += static_cast<char>(0x80 | (cp & 0x3F)); }
    else if (cp < 0x10000) {
        s += static_cast<char>(0xE0 | cp >> 12); s += static_cast<char>(0x80 | (cp >> 6 & 0x3F));
        s += static_cast<char>(0x80 | (cp & 0x3F));
    } else {
        s += static_cast<char>(0xF0 | cp >> 18); s += static_cast<char>(0x80 | (cp >> 12 & 0x3F));
        s += static_cast<char>(0x80 | (cp >> 6 & 0x3F)); s += static_cast<char>(0x80 | (cp & 0x3F));
    }
}

/* One flat JSON object of strings: all a translation file is. */
bool parse_flat_json(const char* p, std::map<std::string, std::string>& out) {
    auto ws = [&] { while (*p == ' ' || *p == '\n' || *p == '\r' || *p == '\t') ++p; };
    auto str = [&](std::string& v) {
        if (*p != '"') return false;
        ++p;
        v.clear();
        while (*p && *p != '"') {
            if (*p != '\\') { v += *p++; continue; }
            ++p;
            switch (*p) {
            case 'n': v += '\n'; break;
            case 't': v += '\t'; break;
            case 'u': {
                unsigned cp = hex4(p + 1);
                p += 4;
                if (cp >= 0xD800 && cp < 0xDC00 && p[1] == '\\' && p[2] == 'u') {
                    cp = 0x10000 + ((cp - 0xD800) << 10) + (hex4(p + 3) - 0xDC00);
                    p += 6;
                }
                append_utf8(v, cp);
                break;
            }
            case 0: return false;
            default: v += *p;
            }
            ++p;
        }
        if (*p != '"') return false;
        ++p;
        return true;
    };
    ws();
    if (*p != '{') return false;
    ++p;
    for (;;) {
        ws();
        if (*p == '}') return true;
        std::string k, v;
        if (!str(k)) return false;
        ws();
        if (*p != ':') return false;
        ++p;
        ws();
        if (!str(v)) return false;
        if (k.empty() || k[0] != '@') out[k] = v;
        ws();
        if (*p == ',') ++p;
        else return *p == '}';
    }
}

/* The %-conversions of a format string, in order. A translation must keep them exactly
 * (snprintf would read the wrong argument otherwise); a date format may reorder them. */
std::vector<std::string> format_specs(const std::string& s) {
    std::vector<std::string> out;
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] != '%') continue;
        size_t j = i + 1;
        if (j < s.size() && s[j] == '%') { i = j; continue; }
        while (j < s.size() && std::strchr("0123456789.-+ #l", s[j])) ++j;
        if (j < s.size()) out.push_back(s.substr(i, j - i + 1));
        i = j;
    }
    return out;
}

void load_languages() {
    for (const LangFile* f = kLangFiles; f->code; ++f) {
        int lang = -1;
        for (int i = 0; i < LangCount; ++i)
            if (std::strcmp(kLangCodes[i], f->code) == 0) lang = i;
        if (lang < 0) continue;
        std::map<std::string, std::string> table;
        if (!parse_flat_json(f->json, table)) {
            log_line("lang/%s.json: not valid JSON, ignored\n", f->code);
            continue;
        }
        for (auto& kv : table) {
            std::vector<std::string> want = format_specs(kv.first), got = format_specs(kv.second);
            if (kv.first.find("%Y") != std::string::npos || kv.first.find("%H") != std::string::npos) {
                std::sort(want.begin(), want.end());
                std::sort(got.begin(), got.end());
            }
            if (want != got) {
                log_line("lang/%s.json: \"%s\" changes the %% codes, English used\n", f->code, kv.first.c_str());
                continue;
            }
            g_tr[lang].emplace(kv.first, kv.second);
        }
        log_line("lang/%s.json: %u texts\n", f->code, static_cast<unsigned>(g_tr[lang].size()));
    }
}

bool g_link_connected = false; // set from the core's log lines (cable connected / lost)
void core_log(enum retro_log_level, const char* fmt, ...) {
    char text[1024];
    va_list ap;
    va_start(ap, fmt);
    std::vsnprintf(text, sizeof(text), fmt, ap);
    va_end(ap);
    {
        std::lock_guard<std::mutex> lock(g_log_mx);
        if (g_log) { std::fputs(text, g_log); std::fflush(g_log); }
    }
    // The cable has no other way to tell the player it plugged in or dropped.
    // (Called from retro_run, on the main thread.)
    if (std::strstr(text, "link cable connected")) {
        g_link_connected = true;
        toast(T("Câble link connecté", "Link cable connected"));
    } else if (std::strstr(text, "link cable lost") || std::strstr(text, "link cable unplugged")) {
        g_link_connected = false;
        if (std::strstr(text, "lost")) toast(T("Câble link perdu", "Link cable lost"));
    }
    else if (std::strstr(text, "link cable failed")) toast(T("Câble link : échec de connexion", "Link cable: could not connect"));
}

// ---------------------------------------------------------------- files --
bool file_exists(const std::string& path) {
    struct stat st;
    return stat(path.c_str(), &st) == 0 && S_ISREG(st.st_mode);
}

bool read_file(const std::string& path, std::vector<uint8_t>& out) {
    FILE* f = std::fopen(path.c_str(), "rb");
    if (!f) return false;
    std::fseek(f, 0, SEEK_END);
    const long size = std::ftell(f);
    std::fseek(f, 0, SEEK_SET);
    if (size < 0) { std::fclose(f); return false; }
    out.resize(static_cast<size_t>(size));
    const bool ok = size == 0 || std::fread(out.data(), 1, out.size(), f) == out.size();
    std::fclose(f);
    return ok;
}

/* Write to <path>.tmp, then swap it in. A crash or a pulled card mid-write leaves the
 * previous file whole (or the .tmp beside it), never a truncated save. */
bool write_file_atomic(const std::string& path, const void* data, size_t size) {
    const std::string tmp = path + ".tmp";
    FILE* f = std::fopen(tmp.c_str(), "wb");
    if (!f) return false;
    const bool ok = std::fwrite(data, 1, size, f) == size;
    std::fflush(f);
    std::fclose(f);
    if (!ok) { std::remove(tmp.c_str()); return false; }
    std::remove(path.c_str());               // FAT rename does not replace
    return std::rename(tmp.c_str(), path.c_str()) == 0;
}

std::string lower(std::string s) {
    for (char& c : s) if (c >= 'A' && c <= 'Z') c = static_cast<char>(c - 'A' + 'a');
    return s;
}

std::string stem(const std::string& name) {
    const size_t dot = name.find_last_of('.');
    return dot == std::string::npos ? name : name.substr(0, dot);
}

/* The desktop's _pretty(): drop the "(USA)", "(Japan) (En)", "[!]" dump tags. */
std::string pretty(const std::string& s) {
    std::string cut = s.substr(0, s.find(" ("));
    cut = cut.substr(0, cut.find(" ["));
    while (!cut.empty() && cut.back() == ' ') cut.pop_back();
    return cut.empty() ? s : cut;
}

std::vector<std::string> list_roms() {
    std::vector<std::string> out;
    DIR* dir = opendir(kRomDir);
    if (!dir) return out;
    while (dirent* e = readdir(dir)) {
        const std::string name = e->d_name;
        const size_t dot = name.find_last_of('.');
        if (dot == std::string::npos || name[0] == '.') continue;
        const std::string ext = lower(name.substr(dot + 1));
        if (ext == "ngp" || ext == "ngc" || ext == "npc") out.push_back(name);
    }
    closedir(dir);
    std::sort(out.begin(), out.end(), [](const std::string& a, const std::string& b) {
        return lower(a) < lower(b);
    });
    return out;
}

// ---------------------------------------------------------------- settings --
enum class Display { Full = 0, Sharp = 1 };
enum Sort { SortName, SortLast, SortPlays, SortTime, SortAdded, SortCount };
enum ConsoleChoice { ConsoleAuto = 0, ConsoleColour = 1, ConsoleMono = 2 };
enum LinkChoice { LinkOff = 0, LinkHost = 1, LinkJoin = 2 };

/* Everything a Switch button can do in game. Each action holds a MASK of Switch buttons
 * (the defaults give NGPC A both B and Y). − is never assignable: it opens the menu; the
 * left stick always steers too. */
enum Action { ActUp, ActDown, ActLeft, ActRight, ActA, ActB, ActOption,
              ActRewind, ActFast, ActSave, ActLoad, ActCount };
const uint64_t kDefaultKeys[ActCount] = {
    HidNpadButton_Up, HidNpadButton_Down, HidNpadButton_Left, HidNpadButton_Right,
    HidNpadButton_B | HidNpadButton_Y,          // the NGPC's A is its LEFT button
    HidNpadButton_A | HidNpadButton_X,
    HidNpadButton_Plus,
    HidNpadButton_ZL, HidNpadButton_ZR,         // rewind, fast-forward: the triggers
    0, 0};                                      // save / load state: the player's choice

struct ButtonName { uint64_t bit; const char* fr; const char* en; };
const ButtonName kButtonNames[] = {
    {HidNpadButton_A, "A", "A"}, {HidNpadButton_B, "B", "B"}, {HidNpadButton_X, "X", "X"},
    {HidNpadButton_Y, "Y", "Y"}, {HidNpadButton_L, "L", "L"}, {HidNpadButton_R, "R", "R"},
    {HidNpadButton_ZL, "ZL", "ZL"}, {HidNpadButton_ZR, "ZR", "ZR"}, {HidNpadButton_Plus, "+", "+"},
    {HidNpadButton_StickL, "L3", "L3"}, {HidNpadButton_StickR, "R3", "R3"},
    {HidNpadButton_Up, "Croix haut", "D-pad up"}, {HidNpadButton_Down, "Croix bas", "D-pad down"},
    {HidNpadButton_Left, "Croix gauche", "D-pad left"}, {HidNpadButton_Right, "Croix droite", "D-pad right"},
    {HidNpadButton_LeftSL, "SL", "SL"}, {HidNpadButton_LeftSR, "SR", "SR"},
    {HidNpadButton_RightSL, "SL", "SL"}, {HidNpadButton_RightSR, "SR", "SR"}};

uint64_t capturable_mask() {
    uint64_t m = 0;
    for (const ButtonName& b : kButtonNames) m |= b.bit;
    return m;
}

struct Settings {
    Display display = Display::Full;
    bool japanese = false;        // console language the BIOS reports to the game
    int slot = 1;
    int sort = SortName;
    bool bios_boot = false;       // full power-on through the official BIOS
    int console = ConsoleAuto;
    uint64_t keys[ActCount];
    bool rewind = true;
    int fast_speed = 4;           // emulated frames per shown frame
    bool fast_toggle = false;     // false: hold the button; true: press to switch on / off
    std::string bios_path;        // the BIOS file the player picked, empty = look beside the program
    int link = LinkOff;
    std::string link_host;
    int ui_lang = -1;             // -1: follow the Switch; else a Lang
    int filter = 0;               // Filter: the desktop's screen filters (ngpc_video.py)
    int colour = 0;               // Colour: its colour profiles
    bool smooth = false;          // linear scaling of the game picture
    Settings() { std::memcpy(keys, kDefaultKeys, sizeof(keys)); }
} g_set;

constexpr int kFastSpeeds[] = {2, 3, 4, 6, 8};

void load_settings() {
    FILE* f = std::fopen(kSettings, "r");
    if (!f) return;
    char line[1024];
    while (std::fgets(line, sizeof(line), f)) {
        int v = 0;
        if (std::sscanf(line, "display=%d", &v) == 1) g_set.display = v == 1 ? Display::Sharp : Display::Full;
        else if (std::sscanf(line, "japanese=%d", &v) == 1) g_set.japanese = v != 0;
        else if (std::sscanf(line, "slot=%d", &v) == 1 && v >= 1 && v <= kSlots) g_set.slot = v;
        else if (std::sscanf(line, "sort=%d", &v) == 1 && v >= 0 && v < SortCount) g_set.sort = v;
        else if (std::sscanf(line, "bios_boot=%d", &v) == 1) g_set.bios_boot = v != 0;
        else if (std::sscanf(line, "console=%d", &v) == 1 && v >= 0 && v <= 2) g_set.console = v;
        else if (std::sscanf(line, "rewind=%d", &v) == 1) g_set.rewind = v != 0;
        else if (std::sscanf(line, "fast_speed=%d", &v) == 1 && v >= 2 && v <= 8) g_set.fast_speed = v;
        else if (std::sscanf(line, "fast_toggle=%d", &v) == 1) g_set.fast_toggle = v != 0;
        else if (std::sscanf(line, "link=%d", &v) == 1 && v >= 0 && v <= 2) g_set.link = v;
        else if (std::sscanf(line, "ui_lang=%d", &v) == 1 && v >= -1 && v < LangCount) g_set.ui_lang = v;
        else if (std::sscanf(line, "filter=%d", &v) == 1 && v >= 0 && v <= 3) g_set.filter = v;
        else if (std::sscanf(line, "colour=%d", &v) == 1 && v >= 0 && v <= 2) g_set.colour = v;
        else if (std::sscanf(line, "smooth=%d", &v) == 1) g_set.smooth = v != 0;
        else if (std::strncmp(line, "key", 3) == 0 && line[3] >= '0' && line[3] <= '9') {
            unsigned long long mask = 0;
            if (std::sscanf(line, "key%d=%llx", &v, &mask) == 2 && v >= 0 && v < ActCount)
                g_set.keys[v] = mask & capturable_mask();
        }
        else if (std::strncmp(line, "bios_path=", 10) == 0) {
            g_set.bios_path = line + 10;
            while (!g_set.bios_path.empty() && (g_set.bios_path.back() == '\n' || g_set.bios_path.back() == '\r'))
                g_set.bios_path.pop_back();
        }
        else if (std::strncmp(line, "link_host=", 10) == 0) {
            g_set.link_host = line + 10;
            while (!g_set.link_host.empty() && (g_set.link_host.back() == '\n' || g_set.link_host.back() == '\r'))
                g_set.link_host.pop_back();
        }
    }
    std::fclose(f);
}

void save_settings() {
    char buf[1200];
    std::snprintf(buf, sizeof(buf),
        "display=%d\njapanese=%d\nslot=%d\nsort=%d\nbios_boot=%d\nconsole=%d\n"
        "rewind=%d\nfast_speed=%d\nfast_toggle=%d\nlink=%d\nui_lang=%d\nfilter=%d\ncolour=%d\nsmooth=%d\n"
        "link_host=%s\nbios_path=%s\n",
        static_cast<int>(g_set.display), g_set.japanese ? 1 : 0, g_set.slot, g_set.sort,
        g_set.bios_boot ? 1 : 0, g_set.console, g_set.rewind ? 1 : 0, g_set.fast_speed,
        g_set.fast_toggle ? 1 : 0, g_set.link, g_set.ui_lang, g_set.filter, g_set.colour,
        g_set.smooth ? 1 : 0, g_set.link_host.c_str(), g_set.bios_path.c_str());
    std::string text = buf;
    for (int i = 0; i < ActCount; ++i) {
        std::snprintf(buf, sizeof(buf), "key%d=%llx\n", i, static_cast<unsigned long long>(g_set.keys[i]));
        text += buf;
    }
    write_file_atomic(kSettings, text.data(), text.size());
}

/* The libretro core reads the peer from <system>/ngpcraft_link.cfg when the cable is
 * plugged in (load_link_config in libretro.cpp). The host side needs no address. */
void save_link_config() {
    mkdir(kSysDir, 0777);
    char text[160];
    const int n = std::snprintf(text, sizeof(text), "host = %s\nport = %u\n",
                                g_set.link_host.c_str(), static_cast<unsigned>(kLinkPort));
    write_file_atomic(kLinkCfg, text, static_cast<size_t>(n));
}

// ---------------------------------------------------------------- library (library.json's fields) --
struct Entry {
    bool fav = false;
    int plays = 0;
    double seconds = 0;
    long long last = 0;           // unix time of the last launch
    long long added = 0;          // first time the file was seen
};
std::map<std::string, Entry> g_lib;   // keyed on the ROM file name

void load_library() {
    FILE* f = std::fopen(kLibrary, "r");
    if (!f) return;
    char line[1024];
    while (std::fgets(line, sizeof(line), f)) {
        char* tab = std::strchr(line, '\t');
        if (!tab) continue;
        *tab = 0;
        Entry e;
        int fav = 0;
        if (std::sscanf(tab + 1, "%d\t%d\t%lf\t%lld\t%lld", &fav, &e.plays, &e.seconds, &e.last, &e.added) >= 4) {
            e.fav = fav != 0;
            g_lib[line] = e;
        }
    }
    std::fclose(f);
}

void save_library() {
    std::string text;
    char buf[160];
    for (const auto& kv : g_lib) {
        std::snprintf(buf, sizeof(buf), "\t%d\t%d\t%.0f\t%lld\t%lld\n", kv.second.fav ? 1 : 0,
                      kv.second.plays, kv.second.seconds, kv.second.last, kv.second.added);
        text += kv.first;
        text += buf;
    }
    write_file_atomic(kLibrary, text.data(), text.size());
}

std::string format_playtime(double seconds) {
    const long s = static_cast<long>(seconds);
    char buf[32];
    if (s < 60) return "";
    if (s < 3600) { std::snprintf(buf, sizeof(buf), T("%ld min", "%ld min"), s / 60); return buf; }
    std::snprintf(buf, sizeof(buf), T("%ld h %02ld", "%ld h %02ld"), s / 3600, (s % 3600) / 60);
    return buf;
}

std::string format_last(long long when) {
    if (!when) return "";
    const long long delta = static_cast<long long>(std::time(nullptr)) - when;
    char buf[32];
    if (delta < 300) return g_sym.dot + " " + g_sym.dot + " " + g_sym.dot;
    if (delta < 3600) std::snprintf(buf, sizeof(buf), T("%lld min", "%lld min"), delta / 60);
    else if (delta < 86400) std::snprintf(buf, sizeof(buf), T("%lld h", "%lld h"), delta / 3600);
    else if (delta < 30 * 86400) std::snprintf(buf, sizeof(buf), "%lld %s", delta / 86400, T("j", "d"));
    else {
        const time_t t = static_cast<time_t>(when);
        std::strftime(buf, sizeof(buf), "%Y-%m-%d", std::localtime(&t));
    }
    return buf;
}

/* The desktop's _subtitle(): what the sort keys sort on, so the order is legible. */
std::string subtitle(const std::string& file) {
    auto it = g_lib.find(file);
    if (it == g_lib.end() || it->second.plays == 0) return T("Jamais joué", "Never played");
    const std::string sep = " " + g_sym.dot + " ";
    std::string out = std::to_string(it->second.plays) + g_sym.times;
    const std::string played = format_playtime(it->second.seconds);
    if (!played.empty()) out += sep + played;
    const std::string last = format_last(it->second.last);
    if (!last.empty()) out += sep + last;
    return out;
}

// ---------------------------------------------------------------- official BIOS --
/* Which console a BIOS image belongs to: the same test as libretro.cpp's identify_bios.
 * Each retail dump stamps the machine-type byte 0x6F91 with its own id, and only the
 * colour one addresses a K2GE register. */
enum class BiosKind { None, Colour, Mono, Unknown };
BiosKind g_bios_kind = BiosKind::None;
std::string g_bios_name;     // the file name, for display
std::string g_bios_source;   // its full path
std::vector<uint8_t> g_external_bios;

bool contains(const std::vector<uint8_t>& d, std::initializer_list<uint8_t> pat) {
    const std::vector<uint8_t> p(pat);
    return std::search(d.begin(), d.end(), p.begin(), p.end()) != d.end();
}

BiosKind identify_bios(const std::vector<uint8_t>& data) {
    const bool k2ge = contains(data, {0xE2, 0x87, 0x00});
    if (contains(data, {0xF1, 0x91, 0x6F, 0x00, 0x10}) && k2ge) return BiosKind::Colour;
    if (contains(data, {0xF1, 0x91, 0x6F, 0x00, 0x00}) && !k2ge) return BiosKind::Mono;
    return BiosKind::Unknown;
}

std::string base_name(const std::string& path) {
    const size_t slash = path.find_last_of('/');
    return slash == std::string::npos ? path : path.substr(slash + 1);
}

bool use_bios_file(const std::string& path) {
    std::vector<uint8_t> data;
    if (!read_file(path, data) || data.size() != 65536) return false;
    g_external_bios = data;
    g_bios_source = path;
    g_bios_name = base_name(path);
    g_bios_kind = identify_bios(data);
    log_line("BIOS: %s (%s)\n", path.c_str(), g_bios_kind == BiosKind::Colour ? "colour"
             : g_bios_kind == BiosKind::Mono ? "mono" : "unrecognised");
    return true;
}

/* The file the player picked wins; otherwise the libretro names beside the program. */
void find_bios() {
    g_external_bios.clear();
    g_bios_kind = BiosKind::None;
    g_bios_name.clear();
    g_bios_source.clear();
    if (!g_set.bios_path.empty()) {
        if (use_bios_file(g_set.bios_path)) return;
        log_line("BIOS: the chosen file %s is gone or not 64 KiB\n", g_set.bios_path.c_str());
    }
    for (const char* name : kBiosNames)
        if (use_bios_file(std::string(kBaseDir) + "/" + name)) return;
    log_line("BIOS: none, the built-in HLE BIOS is used\n");
}

/* Hand the BIOS to the core: its system directory is ours, so this file is ours too. */
void install_bios_for_core() {
    mkdir(kSysDir, 0777);
    if (g_external_bios.empty()) { std::remove(kCoreBios); return; }
    std::vector<uint8_t> current;
    if (read_file(kCoreBios, current) && current == g_external_bios) return;
    write_file_atomic(kCoreBios, g_external_bios.data(), g_external_bios.size());
}

/* The machine the game will run on, as libretro.cpp's apply_console_type decides it. */
bool effective_mono() {
    return g_set.console == ConsoleMono ||
           (g_set.console == ConsoleAuto && g_bios_kind == BiosKind::Mono);
}

// ---------------------------------------------------------------- libretro host --
SDL_Renderer* g_renderer = nullptr;
SDL_Texture* g_game_tex = nullptr;
SDL_AudioDeviceID g_audio = 0;
bool g_options_dirty = false;
uint64_t g_buttons = 0;
/* Buttons still held from the shell or the menu (the A that launched the game, the B that
 * closed the menu). They stay masked until released: otherwise the game would read that
 * B as the NGPC's A on its first frames and act on it. */
uint64_t g_input_block = 0;
bool g_mute = false;           // rewinding / the extra frames of fast-forward: no sound
void block_held_buttons(uint64_t held) { g_input_block = held; }

const char* option_value(const char* key) {
    if (!key) return nullptr;
    if (!std::strcmp(key, "ngpcraft_boot_mode")) return g_set.bios_boot ? "bios" : "handoff";
    if (!std::strcmp(key, "ngpcraft_language")) return g_set.japanese ? "japanese" : "english";
    if (!std::strcmp(key, "ngpcraft_console"))
        return g_set.console == ConsoleMono ? "mono" : g_set.console == ConsoleColour ? "color" : "auto";
    if (!std::strcmp(key, "ngpcraft_cart_timing")) return "enabled";
    if (!std::strcmp(key, "ngpcraft_link"))
        return g_set.link == LinkHost ? "host" : g_set.link == LinkJoin ? "join" : "off";
    return nullptr;
}

bool environment(unsigned cmd, void* data) {
    switch (cmd) {
    case RETRO_ENVIRONMENT_GET_VARIABLE: {
        auto* var = static_cast<retro_variable*>(data);
        var->value = option_value(var->key);
        return var->value != nullptr;
    }
    case RETRO_ENVIRONMENT_GET_VARIABLE_UPDATE:
        *static_cast<bool*>(data) = g_options_dirty;
        g_options_dirty = false;
        return true;
    case RETRO_ENVIRONMENT_GET_SYSTEM_DIRECTORY:
    case RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY:
        *static_cast<const char**>(data) = kSysDir;
        return true;
    case RETRO_ENVIRONMENT_SET_PIXEL_FORMAT:
        return *static_cast<const retro_pixel_format*>(data) == RETRO_PIXEL_FORMAT_XRGB8888;
    case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
        static_cast<retro_log_callback*>(data)->log = core_log;
        return true;
    case RETRO_ENVIRONMENT_SET_VARIABLES:
    case RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS:
    case RETRO_ENVIRONMENT_SET_SUPPORT_ACHIEVEMENTS:
    case RETRO_ENVIRONMENT_SET_SUPPORT_NO_GAME:
        return true;
    default:
        return false;
    }
}

// ---------------------------------------------------------------- screen filters --
/* The desktop's look (ngpc_video.py): the same three colour profiles and the same three
 * filters, with the same numbers. */
enum FilterChoice { FilterNone, FilterScanlines, FilterLcdGrid, FilterCrt, FilterCount };
enum ColourChoice { ColourRaw, ColourLcd, ColourVivid, ColourCount };

/* Colour: a 256-entry curve per channel, built when the choice changes. LCD = gamma 0.90,
 * gain 1.02, 8 % towards grey; Vivid = gamma 1.15, gain 1.05. CRT keeps the desktop's
 * x1.08 glow, folded into the curve (the grid can only darken). */
uint8_t g_curve[256];
int g_curve_for = -1;
std::vector<uint32_t> g_frame_buf;

void build_curve() {
    const int key = g_set.colour * 8 + g_set.filter;
    if (key == g_curve_for) return;
    g_curve_for = key;
    double gamma = 1.0, gain = 1.0;
    if (g_set.colour == ColourLcd) { gamma = 0.90; gain = 1.02; }
    if (g_set.colour == ColourVivid) { gamma = 1.15; gain = 1.05; }
    if (g_set.filter == FilterCrt) gain *= 1.08;
    for (int i = 0; i < 256; ++i)
        g_curve[i] = static_cast<uint8_t>(std::min(1.0, std::pow(i / 255.0, gamma) * gain) * 255.0 + 0.5);
}

void video_refresh(const void* data, unsigned width, unsigned height, size_t pitch) {
    if (!data || !g_game_tex || width != kGameW || height != kGameH) return;
    build_curve();
    if (g_set.colour == ColourRaw && g_set.filter != FilterCrt) {
        SDL_UpdateTexture(g_game_tex, nullptr, data, static_cast<int>(pitch));
        return;
    }
    g_frame_buf.resize(kGameW * kGameH);
    const bool mute = g_set.colour == ColourLcd;
    for (unsigned y = 0; y < height; ++y) {
        const uint32_t* row = reinterpret_cast<const uint32_t*>(static_cast<const uint8_t*>(data) + y * pitch);
        uint32_t* out = &g_frame_buf[y * kGameW];
        for (unsigned x = 0; x < width; ++x) {
            const uint32_t c = row[x];
            unsigned r = g_curve[c >> 16 & 0xFF], g = g_curve[c >> 8 & 0xFF], b = g_curve[c & 0xFF];
            if (mute) {                       // out * 0.92 + mean * 0.08
                const unsigned luma = (r + g + b) / 3;
                r = (r * 236 + luma * 20) >> 8;
                g = (g * 236 + luma * 20) >> 8;
                b = (b * 236 + luma * 20) >> 8;
            }
            out[x] = 0xFF000000u | r << 16 | g << 8 | b;
        }
    }
    SDL_UpdateTexture(g_game_tex, nullptr, g_frame_buf.data(), kGameW * 4);
}

/* The NGPC runs at 59.95 Hz and the Switch shows 60, one emulated frame per vsync: the
 * core then makes 0.08 % more sound than the speaker plays. The queue is held under a
 * ceiling (no creeping delay) by dropping a batch now and then. */
size_t audio_batch(const int16_t* data, size_t frames) {
    if (!g_audio || g_mute) return frames;
    if (SDL_GetQueuedAudioSize(g_audio) < static_cast<Uint32>(kBytesPerFrameAudio * 6))
        SDL_QueueAudio(g_audio, data, static_cast<Uint32>(frames * 4));
    return frames;
}

void audio_sample(int16_t left, int16_t right) {
    const int16_t pair[2] = {left, right};
    audio_batch(pair, 1);
}

void input_poll() {}

int16_t input_state(unsigned port, unsigned device, unsigned index, unsigned id) {
    if (port != 0 || device != RETRO_DEVICE_JOYPAD) return 0;
    uint64_t mask = 0;
    switch (id) {
    case RETRO_DEVICE_ID_JOYPAD_UP:    mask = g_set.keys[ActUp] | HidNpadButton_StickLUp; break;
    case RETRO_DEVICE_ID_JOYPAD_DOWN:  mask = g_set.keys[ActDown] | HidNpadButton_StickLDown; break;
    case RETRO_DEVICE_ID_JOYPAD_LEFT:  mask = g_set.keys[ActLeft] | HidNpadButton_StickLLeft; break;
    case RETRO_DEVICE_ID_JOYPAD_RIGHT: mask = g_set.keys[ActRight] | HidNpadButton_StickLRight; break;
    // The libretro core reads RetroPad B as NGPC A, RetroPad A as NGPC B.
    case RETRO_DEVICE_ID_JOYPAD_B:     mask = g_set.keys[ActA]; break;
    case RETRO_DEVICE_ID_JOYPAD_A:     mask = g_set.keys[ActB]; break;
    case RETRO_DEVICE_ID_JOYPAD_START: mask = g_set.keys[ActOption]; break;
    default: return 0;
    }
    return (g_buttons & mask) ? 1 : 0;
}

// ---------------------------------------------------------------- drawing primitives --
void set_color(Rgb c, Uint8 a = 255) {
    SDL_SetRenderDrawBlendMode(g_renderer, a == 255 ? SDL_BLENDMODE_NONE : SDL_BLENDMODE_BLEND);
    SDL_SetRenderDrawColor(g_renderer, c.r, c.g, c.b, a);
}

void fill(int x, int y, int w, int h, Rgb c, Uint8 a = 255) {
    set_color(c, a);
    SDL_Rect rc{x, y, w, h};
    SDL_RenderFillRect(g_renderer, &rc);
}

void fill_round(int x, int y, int w, int h, int r, Rgb c, Uint8 a = 255) {
    r = std::min(r, std::min(w, h) / 2);
    set_color(c, a);
    SDL_Rect mid{x, y + r, w, h - 2 * r};
    SDL_RenderFillRect(g_renderer, &mid);
    for (int i = 0; i < r; ++i) {
        const double dy = r - i - 0.5;
        const int inset = r - static_cast<int>(std::lround(std::sqrt(double(r) * r - dy * dy)));
        SDL_Rect top{x + inset, y + i, w - 2 * inset, 1};
        SDL_Rect bot{x + inset, y + h - 1 - i, w - 2 * inset, 1};
        SDL_RenderFillRect(g_renderer, &top);
        SDL_RenderFillRect(g_renderer, &bot);
    }
}

/* A rounded outline = the outer rounded fill minus the inner one, drawn as a frame. */
void frame_round(int x, int y, int w, int h, int r, int t, Rgb c, Rgb inside) {
    fill_round(x, y, w, h, r, c);
    fill_round(x + t, y + t, w - 2 * t, h - 2 * t, std::max(0, r - t), inside);
}

void circle(int cx, int cy, int r, Rgb c) { fill_round(cx - r, cy - r, 2 * r, 2 * r, r, c); }

void polygon_fan(const std::vector<SDL_FPoint>& pts, SDL_FPoint centre, Rgb c) {
    std::vector<SDL_Vertex> v;
    const SDL_Color sc = col(c);
    for (size_t i = 0; i < pts.size(); ++i) {
        v.push_back(SDL_Vertex{centre, sc, {0, 0}});
        v.push_back(SDL_Vertex{pts[i], sc, {0, 0}});
        v.push_back(SDL_Vertex{pts[(i + 1) % pts.size()], sc, {0, 0}});
    }
    SDL_SetRenderDrawBlendMode(g_renderer, SDL_BLENDMODE_BLEND);
    SDL_RenderGeometry(g_renderer, nullptr, v.data(), static_cast<int>(v.size()), nullptr, 0);
}

void star(float cx, float cy, float r, Rgb c, bool filled = true) {
    std::vector<SDL_FPoint> pts;
    for (int i = 0; i < 10; ++i) {
        const float a = -1.5707963f + i * 0.6283185f;
        const float rr = (i % 2) ? r * 0.45f : r;
        pts.push_back(SDL_FPoint{cx + rr * std::cos(a), cy + rr * std::sin(a)});
    }
    polygon_fan(pts, SDL_FPoint{cx, cy}, c);
    if (!filled) star(cx, cy + r * 0.06f, r * 0.55f, kBgCard);   // ☆: a hollow centre
}

void diamond(int cx, int cy, int r, Rgb c) {
    set_color(c);
    for (int dy = -r; dy <= r; ++dy) {
        const int half = r - std::abs(dy);
        SDL_Rect line{cx - half, cy + dy, 2 * half + 1, 1};
        SDL_RenderFillRect(g_renderer, &line);
    }
}

// ---------------------------------------------------------------- text --
TTF_Font* g_font_small = nullptr;   // stats line, hints
TTF_Font* g_font_card = nullptr;    // card names
TTF_Font* g_font = nullptr;         // rail, rows
TTF_Font* g_font_title = nullptr;   // page titles
std::map<std::string, SDL_Texture*> g_text_cache;

/* The Switch's shared fonts split the world: Standard holds Latin and Japanese, the
 * Chinese ones mostly hold Han characters. Each size is a CHAIN of them; a character is
 * drawn with the first font of the chain that has it. The chain's order follows the
 * language, so a Chinese UI draws shared Han characters in Chinese shapes. */
std::map<TTF_Font*, std::vector<TTF_Font*>> g_chain;   // primary -> every font, primary first

void clear_text_cache() {
    for (auto& kv : g_text_cache) SDL_DestroyTexture(kv.second);
    g_text_cache.clear();
}

uint32_t utf8_decode(const std::string& s, size_t& i) {
    const unsigned char c = static_cast<unsigned char>(s[i++]);
    int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
    uint32_t cp = extra == 3 ? c & 0x07 : extra == 2 ? c & 0x0F : extra == 1 ? c & 0x1F : c;
    while (extra-- > 0 && i < s.size()) cp = cp << 6 | (static_cast<unsigned char>(s[i++]) & 0x3F);
    return cp;
}

TTF_Font* font_for(TTF_Font* font, uint32_t cp) {
    const auto it = g_chain.find(font);
    if (it == g_chain.end()) return font;
    for (TTF_Font* f : it->second)
        if (TTF_GlyphIsProvided32(f, cp)) return f;
    return font;
}

/* The text cut where the font changes. */
std::vector<std::pair<TTF_Font*, std::string>> text_runs(TTF_Font* font, const std::string& text) {
    std::vector<std::pair<TTF_Font*, std::string>> runs;
    const auto it = g_chain.find(font);
    if (it == g_chain.end() || it->second.size() < 2) { runs.push_back({font, text}); return runs; }
    for (size_t i = 0; i < text.size();) {
        const size_t start = i;
        TTF_Font* f = font_for(font, utf8_decode(text, i));
        if (runs.empty() || runs.back().first != f) runs.push_back({f, ""});
        runs.back().second.append(text, start, i - start);
    }
    return runs;
}

void check_symbols(TTF_Font* font) {
    if (!font) return;
    auto has = [font](Uint32 cp) { return TTF_GlyphIsProvided32(font_for(font, cp), cp) != 0; };
    if (!has(0x2039) || !has(0x203A)) { g_sym.lt = "<"; g_sym.gt = ">"; }
    if (!has(0x2026)) g_sym.ellipsis = "...";
    if (!has(0x00D7)) g_sym.times = "x";
    if (!has(0x00B7)) g_sym.dot = "-";
    log_line("font symbols: %s %s %s %s %s\n", g_sym.lt.c_str(), g_sym.gt.c_str(),
             g_sym.ellipsis.c_str(), g_sym.times.c_str(), g_sym.dot.c_str());
}

int text_width(TTF_Font* font, const std::string& text) {
    if (!font || text.empty()) return 0;
    int total = 0;
    for (const auto& run : text_runs(font, text)) {
        int w = 0, h = 0;
        TTF_SizeUTF8(run.first, run.second.c_str(), &w, &h);
        total += w;
    }
    return total;
}

/* One surface for the whole text, every run on the primary font's baseline. */
SDL_Surface* render_text(TTF_Font* font, const std::string& text, Rgb c) {
    const auto runs = text_runs(font, text);
    if (runs.size() == 1) return TTF_RenderUTF8_Blended(runs[0].first, text.c_str(), col(c));
    std::vector<SDL_Surface*> parts;
    int w = 0;
    for (const auto& run : runs) {
        SDL_Surface* part = TTF_RenderUTF8_Blended(run.first, run.second.c_str(), col(c));
        parts.push_back(part);
        if (part) w += part->w;
    }
    const int ascent = TTF_FontAscent(font);
    SDL_Surface* out = w > 0 ? SDL_CreateRGBSurfaceWithFormat(0, w, TTF_FontHeight(font), 32, SDL_PIXELFORMAT_ARGB8888)
                             : nullptr;
    int x = 0;
    for (size_t i = 0; i < parts.size(); ++i) {
        if (!parts[i]) continue;
        if (out) {
            SDL_SetSurfaceBlendMode(parts[i], SDL_BLENDMODE_NONE);   // copied as is, alpha included
            SDL_Rect dst{x, ascent - TTF_FontAscent(runs[i].first), parts[i]->w, parts[i]->h};
            SDL_BlitSurface(parts[i], nullptr, out, &dst);
        }
        x += parts[i]->w;
        SDL_FreeSurface(parts[i]);
    }
    return out;
}

/* align: 0 left, 1 centre, 2 right. Returns the width drawn. */
int draw_text(TTF_Font* font, const std::string& text, int x, int y, Rgb c, int align = 0) {
    if (!font || text.empty()) return 0;
    char key_prefix[40];
    std::snprintf(key_prefix, sizeof(key_prefix), "%p|%02x%02x%02x|", (void*)font, c.r, c.g, c.b);
    const std::string key = key_prefix + text;
    SDL_Texture* tex = nullptr;
    auto it = g_text_cache.find(key);
    if (it != g_text_cache.end()) {
        tex = it->second;
    } else {
        if (g_text_cache.size() > 600) clear_text_cache();
        SDL_Surface* s = render_text(font, text, c);
        if (!s) return 0;
        tex = SDL_CreateTextureFromSurface(g_renderer, s);
        SDL_FreeSurface(s);
        if (!tex) return 0;
        SDL_SetTextureScaleMode(tex, SDL_ScaleModeLinear);   // smooth if scaled when docked
        g_text_cache[key] = tex;
    }
    int w = 0, h = 0;
    SDL_QueryTexture(tex, nullptr, nullptr, &w, &h);
    if (align == 1) x -= w / 2;
    else if (align == 2) x -= w;
    SDL_Rect dst{x, y, w, h};
    SDL_RenderCopy(g_renderer, tex, nullptr, &dst);
    return w;
}

size_t utf8_next(const std::string& s, size_t i) {
    ++i;
    while (i < s.size() && (static_cast<unsigned char>(s[i]) & 0xC0) == 0x80) ++i;
    return i;
}

/* Longest prefix of `s` that fits `max_w`, with "…" when cut. */
std::string ellipsize(TTF_Font* font, const std::string& s, int max_w) {
    if (text_width(font, s) <= max_w) return s;
    std::string best;
    for (size_t i = 0; i < s.size(); i = utf8_next(s, i)) {
        const std::string candidate = s.substr(0, utf8_next(s, i)) + g_sym.ellipsis;
        if (text_width(font, candidate) > max_w) break;
        best = candidate;
    }
    return best.empty() ? g_sym.ellipsis : best;
}

/* The card title: two lines at most, word-wrapped, the second one ellipsized. */
std::vector<std::string> wrap2(TTF_Font* font, const std::string& s, int max_w) {
    if (text_width(font, s) <= max_w) return {s};
    size_t cut = 0;
    for (size_t i = s.find(' '); i != std::string::npos; i = s.find(' ', i + 1)) {
        if (text_width(font, s.substr(0, i)) > max_w) break;
        cut = i;
    }
    if (cut == 0) {                          // one long word: cut on characters
        for (size_t i = 0; i < s.size(); i = utf8_next(s, i)) {
            if (text_width(font, s.substr(0, utf8_next(s, i))) > max_w) break;
            cut = utf8_next(s, i);
        }
        return {s.substr(0, cut), ellipsize(font, s.substr(cut), max_w)};
    }
    return {s.substr(0, cut), ellipsize(font, s.substr(cut + 1), max_w)};
}

/* A Switch-style button glyph: a disc for A/B/X/Y, a pill for the rest. */
int draw_button(const char* label, int x, int y) {
    const int h = 30;
    const int tw = text_width(g_font_small, label);
    const bool disc = std::strlen(label) == 1 && std::strchr("ABXY", label[0]);
    const int w = disc ? h : std::max(h, tw + 18);
    if (disc) circle(x + h / 2, y + h / 2, h / 2, kText);
    else fill_round(x, y, w, h, h / 2, kText);
    draw_text(g_font_small, label, x + w / 2, y + 3, kBgWindow, 1);
    return w;
}

/* The hint bar: right-aligned pairs of (button, action). */
void draw_hints(const std::vector<std::pair<const char*, std::string>>& hints, int right, int y) {
    int x = right;
    for (auto it = hints.rbegin(); it != hints.rend(); ++it) {
        const int tw = text_width(g_font_small, it->second);
        x -= tw;
        draw_text(g_font_small, it->second, x, y + 3, kTextDim);
        const int bw = std::strlen(it->first) == 1 && std::strchr("ABXY", it->first[0])
                           ? 30 : std::max(30, text_width(g_font_small, it->first) + 18);
        x -= bw + 10;
        draw_button(it->first, x, y);
        x -= 30;
    }
}

// ---------------------------------------------------------------- toast --
std::string g_toast;
int g_toast_frames = 0;
void toast(const std::string& text) { g_toast = text; g_toast_frames = 150; }

void draw_toast() {
    if (g_toast_frames <= 0) return;
    --g_toast_frames;
    const int w = text_width(g_font, g_toast);
    fill_round(kScreenW / 2 - w / 2 - 24, kScreenH - 120, w + 48, 52, 12, kBgMenu, 240);
    draw_text(g_font, g_toast, kScreenW / 2, kScreenH - 110, kText, 1);
}

// ---------------------------------------------------------------- thumbnails --
/* The desktop's ThumbWorker, on its own CPU core: boot each game headless, sample a few
 * frames, keep the RICHEST one (a boot logo or a fade is not a cover), cache it as PNG.
 * A cover the user put in covers/ wins and is never rendered over. Runs only while the
 * library is on screen -- a game being played gets every cycle. */
struct ThumbResult { std::string file; SDL_Surface* surface; };

struct ThumbWorker {
    Thread thread{};
    bool started = false;
    std::atomic<bool> stop{false};
    std::atomic<int> done{0};
    int total = 0;
    std::vector<std::string> todo;
    std::mutex mx;
    std::vector<ThumbResult> ready;
} g_thumbs;

std::map<std::string, SDL_Texture*> g_covers;   // ROM file name -> texture
std::set<std::string> g_no_cover;               // nothing to show; keep the placeholder

std::string thumb_path(const std::string& file) {
    return std::string(kThumbDir) + "/" + stem(file) + ".v" + std::to_string(kThumbVersion) + ".png";
}

std::string custom_cover(const std::string& file) {
    static const char* exts[] = {".png", ".jpg", ".jpeg", ".bmp", ".webp"};
    for (const char* ext : exts) {
        const std::string p = std::string(kCoverDir) + "/" + stem(file) + ext;
        if (file_exists(p)) return p;
    }
    return "";
}

int content_score(const uint16_t* fb, int n) {
    std::set<uint16_t> seen;
    for (int i = 0; i < n; i += 4) {
        seen.insert(fb[i]);
        if (seen.size() > 64) break;
    }
    return static_cast<int>(seen.size());
}

SDL_Surface* render_thumbnail(const std::string& file) {
    std::vector<uint8_t> rom;
    if (!read_file(std::string(kRomDir) + "/" + file, rom) || rom.size() < 0x30) return nullptr;
    ngpc_t* m = ngpc_create();
    if (!m) return nullptr;
    struct Guard { ngpc_t* m; ~Guard() { if (m) ngpc_destroy(m); } } guard{m};   // an exception must not leak it
    if (ngpc_load_rom(m, rom.data(), rom.size()) != 0) return nullptr;
    ngpc_set_language(m, 1);
    ngpc_set_timing_silicon(m, 10u, 8u);
    ngpc_set_k1ge_console(m, effective_mono() ? 1 : 0);   // the cover shows the console you play on
    if (g_external_bios.size() != 65536 ||
        ngpc_load_bios(m, g_external_bios.data(), g_external_bios.size()) != 0)
        ngpc_load_bios(m, ngpcraft_firmware::bios_hle, ngpcraft_firmware::bios_hle_size);
    ngpc_reset(m, NGPC_RESET_HANDOFF);

    std::vector<uint16_t> fb(kGameW * kGameH), best(kGameW * kGameH);
    std::vector<int16_t> sink(8192);
    int best_score = -1, done = 0;
    for (int target : kThumbFrames) {
        while (done < target && !g_thumbs.stop) {
            const int n = std::min(30, target - done);
            ngpc_summary_t summary{};
            ngpc_run_frames(m, static_cast<uint32_t>(n), static_cast<uint32_t>(n) * 2000000u, &summary);
            ngpc_get_audio(m, sink.data(), static_cast<uint32_t>(sink.size() / 2));
            done += n;
            if (summary.executed == 0) { done = target; break; }
        }
        if (g_thumbs.stop) break;
        ngpc_get_framebuffer(m, fb.data(), static_cast<uint32_t>(fb.size()));
        const int score = content_score(fb.data(), static_cast<int>(fb.size()));
        if (score > best_score) { best_score = score; best = fb; }
        if (best_score >= kThumbGoodEnough) break;
    }
    guard.m = nullptr;
    ngpc_destroy(m);
    if (g_thumbs.stop || best_score <= kThumbBlankScore) return nullptr;
    SDL_Surface* s = SDL_CreateRGBSurfaceWithFormat(0, kGameW, kGameH, 32, SDL_PIXELFORMAT_ARGB8888);
    if (!s) return nullptr;
    for (int y = 0; y < kGameH; ++y) {
        Uint32* row = reinterpret_cast<Uint32*>(static_cast<Uint8*>(s->pixels) + y * s->pitch);
        for (int x = 0; x < kGameW; ++x) {
            const uint16_t p = best[y * kGameW + x];
            row[x] = 0xFF000000u | ((p & 0xF) * 17u) << 16 | (((p >> 4) & 0xF) * 17u) << 8 |
                     ((p >> 8) & 0xF) * 17u;
        }
    }
    return s;
}

void thumb_thread(void*) {
    for (const std::string& file : g_thumbs.todo) {
        if (g_thumbs.stop) break;
        SDL_Surface* s = nullptr;
        const std::string cover = custom_cover(file);
        if (!cover.empty()) s = IMG_Load(cover.c_str());
        if (!s && file_exists(thumb_path(file))) s = IMG_Load(thumb_path(file).c_str());
        if (!s) {
            const Uint64 t0 = SDL_GetTicks64();
            try { s = render_thumbnail(file); }
            catch (...) { log_current_exception("thumbnail"); }
            log_line("thumbnail %s: %s in %llu ms\n", s ? "rendered" : "blank", file.c_str(),
                     static_cast<unsigned long long>(SDL_GetTicks64() - t0));
            if (s && IMG_SavePNG(s, thumb_path(file).c_str()) != 0)
                log_line("thumbnail not cached: %s\n", file.c_str());
        }
        if (g_thumbs.stop) { if (s) SDL_FreeSurface(s); break; }
        {
            std::lock_guard<std::mutex> lock(g_thumbs.mx);
            g_thumbs.ready.push_back({file, s});
        }
        ++g_thumbs.done;
    }
}

void stop_thumbnails() {
    if (!g_thumbs.started) return;
    g_thumbs.stop = true;
    threadWaitForExit(&g_thumbs.thread);
    threadClose(&g_thumbs.thread);
    g_thumbs.started = false;
}

void start_thumbnails(const std::vector<std::string>& roms) {
    stop_thumbnails();
    g_thumbs.todo.clear();
    for (const std::string& f : roms)
        if (!g_covers.count(f) && !g_no_cover.count(f)) g_thumbs.todo.push_back(f);
    g_thumbs.total = static_cast<int>(g_thumbs.todo.size());
    g_thumbs.done = 0;
    if (g_thumbs.todo.empty()) return;
    g_thumbs.stop = false;
    // Core 2, below the UI's priority: the main thread (core 0) never waits on it.
    if (R_SUCCEEDED(threadCreate(&g_thumbs.thread, thumb_thread, nullptr, nullptr,
                                 1024 * 1024, 0x2D, 2)) &&
        R_SUCCEEDED(threadStart(&g_thumbs.thread)))
        g_thumbs.started = true;
    else
        log_line("thumbnail thread could not start\n");
}

/* Main thread: turn finished surfaces into textures, a few per frame. */
void collect_thumbnails() {
    std::vector<ThumbResult> batch;
    {
        std::lock_guard<std::mutex> lock(g_thumbs.mx);
        batch.swap(g_thumbs.ready);
    }
    for (ThumbResult& r : batch) {
        if (r.surface) {
            SDL_Texture* tex = SDL_CreateTextureFromSurface(g_renderer, r.surface);
            SDL_FreeSurface(r.surface);
            if (tex) { g_covers[r.file] = tex; continue; }
        }
        g_no_cover.insert(r.file);
    }
}

void clear_covers() {
    for (auto& kv : g_covers) SDL_DestroyTexture(kv.second);
    g_covers.clear();
    g_no_cover.clear();
}

bool thumbs_busy() { return g_thumbs.started && g_thumbs.done < g_thumbs.total; }

// ---------------------------------------------------------------- game session --
struct Game {
    bool running = false;
    bool bios_boot = false;       // this session powered on through the official BIOS
    std::string file;             // ROM file name
    std::string name;             // without extension
    std::vector<uint8_t> rom;
    std::vector<uint8_t> last_written_save;
    uint32_t machine = 0;         // machine_key() at launch
    unsigned frames = 0;          // frames emulated this session (play time)
} g_game;

std::string save_path() { return std::string(kSaveDir) + "/" + g_game.name + ".srm"; }
std::string state_path(int slot) {
    return std::string(kStateDir) + "/" + g_game.name + ".st" + std::to_string(slot);
}

/* The cartridge save, only when it changed: the libretro core keeps its SAVE_RAM buffer
 * current every frame, so comparing it with what is on the card is all it takes. */
// ---------------------------------------------------------------- the console's coin cell --
/* ONE coin cell per console, not one per cartridge. On hardware a CR2032 keeps the BIOS
 * settings (language, colour theme -- 0x6C00..0x6FFF) and the calendar chip alive whatever
 * is in the slot. The libretro core files both inside each game's save, so on its own it
 * would ask the BIOS setup again for every cartridge and keep one clock per game. This
 * shell keeps them in console.bin, like the desktop's system.ram + system.rtc
 * (core/native_session.py), with the desktop's rules:
 *   - the clock is the console's in both boot modes, and it kept running while the
 *     Switch was off (caught up on the next launch, up to ten years);
 *   - with no cell yet, the clock starts from the Switch's own time;
 *   - the RAM half only exists on a real-BIOS boot; what is kept LIVE is the BIOS's
 *     settings page, the rest stays the first baseline.
 * It is spliced into the core's SAVE_RAM buffer, whose layout is libretro.cpp's SaveRam:
 * 5 x u32, the clock, 12 KiB of battery RAM, two 64 KiB flash tails. */
constexpr size_t kRtcOffset = 5 * sizeof(uint32_t);
constexpr size_t kBatteryOffset = kRtcOffset + sizeof(ngpc_rtc_t);
constexpr size_t kBatterySize = 0x3000;                       // 0x4000..0x6FFF
constexpr size_t kSettingsPage = 0x6C00 - 0x4000, kSettingsPageSize = 0x400;
constexpr uint32_t kCellMagic = 0x4C43474Eu;                  // "NGCL"
constexpr long long kMaxCatchUp = 10LL * 365 * 24 * 3600;

struct CellFile {
    uint32_t magic = kCellMagic, version = 1;
    int64_t saved_at = 0;
    uint32_t has_ram = 0, pad = 0;
    ngpc_rtc_t rtc{};
    uint8_t ram[kBatterySize]{};
};

bool layout_ok(size_t sram_size) {
    return sram_size == kBatteryOffset + kBatterySize + 2 * 0x10000;
}

uint8_t to_bcd(int v) { return static_cast<uint8_t>(((v / 10) << 4) | (v % 10)); }

ngpc_rtc_t switch_clock() {
    const time_t now = std::time(nullptr);
    const std::tm* t = std::localtime(&now);
    ngpc_rtc_t r{};
    r.enable = 1;
    r.year = to_bcd((t->tm_year + 1900 - 2000) % 100);
    r.month = to_bcd(t->tm_mon + 1);
    r.day = to_bcd(t->tm_mday);
    r.hour = to_bcd(t->tm_hour);
    r.minute = to_bcd(t->tm_min);
    r.second = to_bcd(std::min(t->tm_sec, 59));
    r.weekday = static_cast<uint8_t>(t->tm_wday);   // the chip's Sun=0..Sat=6, as C's
    return r;
}

/* Wind a saved clock forward through the core's own BCD carry chain (month ends, leap
 * years): a throwaway machine, nothing else is touched. */
ngpc_rtc_t advance_clock(ngpc_rtc_t r, long long seconds) {
    ngpc_t* m = ngpc_create();
    if (!m) return r;
    ngpc_set_rtc(m, &r);
    ngpc_rtc_advance(m, static_cast<uint32_t>(seconds));
    ngpc_get_rtc(m, &r);
    ngpc_destroy(m);
    return r;
}

bool load_cell(CellFile& c) {
    std::vector<uint8_t> d;
    if (!read_file(kCellFile, d) || d.size() != sizeof(CellFile)) return false;
    std::memcpy(&c, d.data(), sizeof(CellFile));
    if (c.magic != kCellMagic || c.version != 1) return false;
    /* 0x6C7A = the BIOS's "has booted" marker. 00 00 is a cell the BIOS never finished
     * with, FF FF the filler an older version could store: neither holds any setting. */
    const uint8_t* mark = c.ram + (0x6C7A - 0x4000);
    if (mark[0] == mark[1] && (mark[0] == 0x00 || mark[0] == 0xFF)) c.has_ram = 0;
    return true;
}

/* Into the game's save buffer, before the core's first frame takes it in. */
void cell_to_game(uint8_t* sram, size_t size) {
    if (!sram || !layout_ok(size)) {
        log_line("coin cell: save layout not recognised (%zu bytes), left per game\n", size);
        return;
    }
    CellFile c;
    ngpc_rtc_t clock;
    /* The console's cell or a blank one, never what this game's own file holds. Handed over
     * in quick mode too: the core takes the monochrome-game colours from it. */
    std::memset(sram + kBatteryOffset, 0, kBatterySize);
    if (load_cell(c)) {
        clock = c.rtc;
        const long long elapsed = static_cast<long long>(std::time(nullptr)) - c.saved_at;
        if (elapsed > 0 && elapsed <= kMaxCatchUp) clock = advance_clock(clock, elapsed);
        if (c.has_ram) std::memcpy(sram + kBatteryOffset, c.ram, kBatterySize);
        log_line("coin cell: clock caught up %lld s%s\n", elapsed,
                 c.has_ram ? ", BIOS settings restored" : "");
    } else {
        clock = switch_clock();
        log_line("coin cell: none yet, clock set from the Switch\n");
    }
    std::memcpy(sram + kRtcOffset, &clock, sizeof(clock));
}

/* Out of the game's save buffer, at every forced save (menu, HOME, quit). */
void game_to_cell(const uint8_t* sram, size_t size) {
    if (!sram || !layout_ok(size)) return;
    CellFile c;
    const bool had = load_cell(c);
    if (!had) c = CellFile{};
    std::memcpy(&c.rtc, sram + kRtcOffset, sizeof(c.rtc));
    c.saved_at = static_cast<long long>(std::time(nullptr));
    if (g_game.bios_boot) {
        if (!c.has_ram) std::memcpy(c.ram, sram + kBatteryOffset, kBatterySize);   // first baseline
        else std::memcpy(c.ram + kSettingsPage, sram + kBatteryOffset + kSettingsPage, kSettingsPageSize);
        c.has_ram = 1;
    }
    write_file_atomic(kCellFile, &c, sizeof(c));
}

/* The core's SaveRam starts with five u32 (magic, version, rom id, two chip capacities)
 * and then the console clock -- which ticks every second. A periodic check that counted
 * the clock would rewrite the save every two seconds for nothing, wearing the SD card.
 * So `periodic` looks at everything BUT the clock; the forced writes (menu, HOME, quit)
 * take the clock along. */
/* periodic: the clock AND the console RAM (0x4000..0x6FFF) are left out. Both move on
 * every frame -- the BIOS and the game work in that RAM -- so comparing them rewrote the
 * file every 2 s. What a crash must not lose is the cartridge's flash (the game's real
 * saves); the RAM is still written on the menu, on HOME and on leaving the game. */
bool same_save(const uint8_t* data, size_t size, bool periodic) {
    const std::vector<uint8_t>& old = g_game.last_written_save;
    if (old.size() != size) return false;
    if (!periodic || size < kBatteryOffset + kBatterySize)
        return std::memcmp(old.data(), data, size) == 0;
    const size_t after = kBatteryOffset + kBatterySize;
    return std::memcmp(old.data(), data, kRtcOffset) == 0 &&
           std::memcmp(old.data() + after, data + after, size - after) == 0;
}

void flush_save(const uint8_t* data, size_t size, bool periodic = false) {
    if (!data || size == 0) return;
    if (!periodic) game_to_cell(data, size);
    if (same_save(data, size, periodic)) return;
    // Which bytes moved: says at once whether it is the game's save or something else.
    size_t first = 0, last = 0, changed = 0;
    if (g_game.last_written_save.size() == size)
        for (size_t i = 0; i < size; ++i)
            if (g_game.last_written_save[i] != data[i]) { if (!changed++) first = i; last = i; }
    if (write_file_atomic(save_path(), data, size)) {
        g_game.last_written_save.assign(data, data + size);
        log_line("save written: %s (%zu bytes changed, 0x%zx..0x%zx)\n", save_path().c_str(), changed, first, last);
    } else {
        log_line("save FAILED: %s\n", save_path().c_str());
    }
}

void flush_save(bool periodic = false) {
    if (!g_game.running) return;
    flush_save(static_cast<const uint8_t*>(retro_get_memory_data(RETRO_MEMORY_SAVE_RAM)),
               retro_get_memory_size(RETRO_MEMORY_SAVE_RAM), periodic);
}

void bank_playtime() {
    if (!g_game.running || g_game.frames == 0) return;
    g_lib[g_game.file].seconds += g_game.frames / kFps;
    g_game.frames = 0;
    save_library();
}

// ---------------------------------------------------------------- resume --
/* Going back to the library closes the game, but where the player was is kept in
 * states/<rom>.auto and picked up at the next launch. It is only taken on the machine that
 * made it (BIOS, power-on mode, console, language): after a change there, the game starts
 * afresh so that the change shows. The menu's "Restart the game" starts over at any time. */
struct ResumeHead { uint32_t magic, machine; };
constexpr uint32_t kResumeMagic = 0x5352474Eu;      // "NGRS"
std::string resume_path() { return std::string(kStateDir) + "/" + g_game.name + ".auto"; }

uint32_t machine_key() {
    uint32_t h = 2166136261u;
    auto mix = [&h](uint8_t b) { h = (h ^ b) * 16777619u; };
    for (uint8_t b : g_external_bios) mix(b);
    mix(g_game.bios_boot); mix(effective_mono()); mix(g_set.japanese);
    return h;
}

void save_resume() {
    if (!g_game.running) return;
    const size_t size = retro_serialize_size();
    std::vector<uint8_t> buf(sizeof(ResumeHead) + size);
    const ResumeHead head{kResumeMagic, g_game.machine};
    std::memcpy(buf.data(), &head, sizeof(head));
    if (!size || !retro_serialize(buf.data() + sizeof(head), size) ||
        !write_file_atomic(resume_path(), buf.data(), buf.size()))
        log_line("resume point NOT written\n");
}

/* After the save buffer is in place. The core takes that buffer in (and, on a BIOS boot,
 * resets) on its first frame, so one silent frame runs before the state goes in. */
void load_resume() {
    if (g_set.link != LinkOff) return;              // two consoles start together
    std::vector<uint8_t> buf;
    ResumeHead head{};
    const size_t size = retro_serialize_size();
    if (!read_file(resume_path(), buf) || buf.size() != sizeof(head) + size) return;
    std::memcpy(&head, buf.data(), sizeof(head));
    if (head.magic != kResumeMagic || head.machine != g_game.machine) {
        log_line("resume point from another console setup: ignored\n");
        return;
    }
    g_buttons = 0;
    g_mute = true;
    retro_run();
    g_mute = false;
    // The clock kept running meanwhile: the state gets today's, not the one it left with.
    constexpr size_t kStateRtc = 4 * sizeof(uint32_t) + sizeof(ngpc_cpu_t) +
                                 sizeof(ngpc_aux_state_t) + sizeof(ngpc_link_state_t);
    const uint8_t* sram = static_cast<const uint8_t*>(retro_get_memory_data(RETRO_MEMORY_SAVE_RAM));
    if (sram && layout_ok(retro_get_memory_size(RETRO_MEMORY_SAVE_RAM)))
        std::memcpy(buf.data() + sizeof(head) + kStateRtc, sram + kRtcOffset, sizeof(ngpc_rtc_t));
    const bool ok = retro_unserialize(buf.data() + sizeof(head), size);
    log_line("resume point %s\n", ok ? "loaded" : "refused");
    if (ok) toast(T("Partie reprise. Pour recommencer : −, Redémarrer le jeu",
                    "Game resumed. To start over: −, Restart the game"));
}

void audio_restart() {
    if (!g_audio) return;
    SDL_ClearQueuedAudio(g_audio);
    std::vector<uint8_t> silence(kBytesPerFrameAudio * 3, 0);   // a small cushion
    SDL_QueueAudio(g_audio, silence.data(), static_cast<Uint32>(silence.size()));
    SDL_PauseAudioDevice(g_audio, 0);
}

void rewind_new_game();
void rewind_release_memory();

bool start_game(const std::string& file) {
    log_line("launching %s\n", file.c_str());
    stop_thumbnails();
    log_memory("before the game");
    const std::string path = std::string(kRomDir) + "/" + file;
    if (!read_file(path, g_game.rom)) {
        toast(T("Lecture de la ROM impossible", "Could not read the ROM"));
        return false;
    }
    install_bios_for_core();
    retro_game_info info{};
    info.path = path.c_str();
    info.data = g_game.rom.data();
    info.size = g_game.rom.size();
    if (!retro_load_game(&info)) {
        toast(T("Cette ROM n'a pas pu démarrer", "This ROM could not start"));
        g_game.rom.clear();
        return false;
    }
    g_game.file = file;
    g_game.name = stem(file);
    g_game.running = true;
    g_game.bios_boot = g_set.bios_boot && g_bios_kind != BiosKind::None;
    g_game.machine = machine_key();
    g_game.frames = 0;
    g_game.last_written_save.clear();
    rewind_new_game();

    // Before the first retro_run: that is when the core takes the buffer in.
    uint8_t* sram = static_cast<uint8_t*>(retro_get_memory_data(RETRO_MEMORY_SAVE_RAM));
    const size_t sram_size = retro_get_memory_size(RETRO_MEMORY_SAVE_RAM);
    std::vector<uint8_t> disk;
    if (sram && read_file(save_path(), disk)) {
        if (disk.size() == sram_size) {
            std::memcpy(sram, disk.data(), sram_size);
            g_game.last_written_save = disk;
        } else {
            log_line("save %s has %zu bytes, expected %zu: ignored\n",
                     save_path().c_str(), disk.size(), sram_size);
        }
    }
    cell_to_game(sram, sram_size);
    load_resume();
    Entry& e = g_lib[file];
    e.plays += 1;
    e.last = static_cast<long long>(std::time(nullptr));
    if (!e.added) e.added = e.last;
    save_library();
    log_line("game started: %s (%zu bytes)\n", file.c_str(), g_game.rom.size());
    audio_restart();
    log_memory("game loaded");
    return true;
}

void stop_game() {
    if (!g_game.running) return;
    log_line("leaving the game\n");
    save_resume();
    bank_playtime();
    /* Unload syncs the flash into the core's static SAVE_RAM one last time, then the
     * memory interface stops answering -- so keep the pointer, unload, then write. */
    const uint8_t* sram = static_cast<const uint8_t*>(retro_get_memory_data(RETRO_MEMORY_SAVE_RAM));
    const size_t sram_size = retro_get_memory_size(RETRO_MEMORY_SAVE_RAM);
    retro_unload_game();
    flush_save(sram, sram_size);
    g_game.running = false;
    g_game.rom.clear();
    rewind_release_memory();
    g_link_connected = false;
    if (g_audio) {
        SDL_PauseAudioDevice(g_audio, 1);
        SDL_ClearQueuedAudio(g_audio);
    }
}

// ---------------------------------------------------------------- rewind --
/* A ring of save states, one every second frame: 600 of them = 20 seconds (~30 MiB).
 * Holding the rewind button restores them newest first. Not while the link cable is
 * connected: the other console cannot rewind with us. The cartridge's flash is not part
 * of a state (as on the desktop), so a save written by the game is not undone. */
constexpr size_t kRewindSlots = 600;
constexpr unsigned kRewindEvery = 2;
struct Rewind {
    std::vector<std::vector<uint8_t>> ring;
    size_t head = 0, count = 0;
    unsigned tick = 0;
    bool off = false;             // no memory left for it in this game
} g_rw;

void rewind_new_game() { g_rw.off = false; g_rw.head = g_rw.count = 0; g_rw.tick = 0; }
void rewind_reset() { g_rw.head = g_rw.count = 0; g_rw.tick = 0; }

void rewind_capture() {
    if (!g_set.rewind || g_rw.off || g_link_connected) return;
    if (++g_rw.tick % kRewindEvery) return;
    const size_t size = retro_serialize_size();
    if (!size) return;
    if (g_rw.ring.size() < kRewindSlots) g_rw.ring.resize(kRewindSlots);
    std::vector<uint8_t>& slot = g_rw.ring[g_rw.head];
    try {
        slot.resize(size);
    } catch (const std::bad_alloc&) {
        log_memory("full, rewind switched off for this game");
        rewind_release_memory();
        g_rw.off = true;
        return;
    }
    if (!retro_serialize(slot.data(), size)) return;
    g_rw.head = (g_rw.head + 1) % kRewindSlots;
    g_rw.count = std::min(g_rw.count + 1, kRewindSlots);
}

bool rewind_step() {
    if (!g_rw.count) return false;
    g_rw.head = (g_rw.head + kRewindSlots - 1) % kRewindSlots;
    --g_rw.count;
    const std::vector<uint8_t>& slot = g_rw.ring[g_rw.head];
    return retro_unserialize(slot.data(), slot.size());
}

void rewind_release_memory() {
    g_rw.ring.clear();
    g_rw.ring.shrink_to_fit();
    rewind_reset();
}

void save_state(int slot) {
    const size_t size = retro_serialize_size();
    std::vector<uint8_t> buf(size);
    char msg[96];
    if (size && retro_serialize(buf.data(), size) &&
        write_file_atomic(state_path(slot), buf.data(), size))
        std::snprintf(msg, sizeof(msg), T("État %d sauvegardé", "State %d saved"), slot);
    else
        std::snprintf(msg, sizeof(msg), T("Échec de la sauvegarde d'état %d", "Could not save state %d"), slot);
    toast(msg);
}

void load_state(int slot) {
    std::vector<uint8_t> buf;
    char msg[96];
    if (!read_file(state_path(slot), buf))
        std::snprintf(msg, sizeof(msg), T("Emplacement %d vide", "Slot %d is empty"), slot);
    else if (!retro_unserialize(buf.data(), buf.size()))
        std::snprintf(msg, sizeof(msg), T("État %d incompatible avec cette version", "State %d does not fit this version"), slot);
    else {
        std::snprintf(msg, sizeof(msg), T("État %d chargé", "State %d loaded"), slot);
        rewind_reset();          // the old timeline is not this one any more
    }
    toast(msg);
}

SDL_Rect game_rect() {
    if (g_set.display == Display::Sharp) {
        const int w = kGameW * 4, h = kGameH * 4;        // 640 x 608, whole pixels
        return SDL_Rect{(kScreenW - w) / 2, (kScreenH - h) / 2, w, h};
    }
    const int h = kScreenH;                               // fill the height, keep 20:19
    const int w = h * kGameW / kGameH;
    return SDL_Rect{(kScreenW - w) / 2, 0, w, h};
}

/* The filter: a 4x4 pattern per game pixel (640 x 608, the sharp-pixels size), laid
 * over the picture in MOD blending (it multiplies). Exact in sharp pixels; in full height
 * it is scaled linearly, so the lines stay even instead of 4 or 5 pixels at random. */
SDL_Texture* g_filter_tex = nullptr;
int g_filter_for = -1;

void build_filter() {
    if (g_set.filter == g_filter_for) return;
    g_filter_for = g_set.filter;
    if (g_filter_tex) { SDL_DestroyTexture(g_filter_tex); g_filter_tex = nullptr; }
    if (g_set.filter == FilterNone) return;
    constexpr int k = 4;
    float row[k], colw[k];
    for (int i = 0; i < k; ++i) row[i] = colw[i] = 1.f;
    if (g_set.filter == FilterScanlines || g_set.filter == FilterCrt) {
        row[k - 1] = g_set.filter == FilterCrt ? 0.45f : 0.55f;
        row[k - 2] = 0.75f;
    }
    if (g_set.filter == FilterLcdGrid) row[k - 1] = colw[k - 1] = 0.62f;
    if (g_set.filter == FilterCrt) colw[k - 1] = 0.85f;
    const int w = kGameW * k, h = kGameH * k;
    std::vector<uint32_t> px(static_cast<size_t>(w) * h);
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x) {
            const unsigned v = static_cast<unsigned>(row[y % k] * colw[x % k] * 255.f + 0.5f);
            px[static_cast<size_t>(y) * w + x] = 0xFF000000u | v << 16 | v << 8 | v;
        }
    g_filter_tex = SDL_CreateTexture(g_renderer, SDL_PIXELFORMAT_RGB888, SDL_TEXTUREACCESS_STATIC, w, h);
    if (!g_filter_tex) return;
    SDL_UpdateTexture(g_filter_tex, nullptr, px.data(), w * 4);
    SDL_SetTextureBlendMode(g_filter_tex, SDL_BLENDMODE_MOD);
}

void draw_game() {
    const SDL_Rect dst = game_rect();
    SDL_SetTextureScaleMode(g_game_tex, g_set.smooth ? SDL_ScaleModeLinear : SDL_ScaleModeNearest);
    SDL_RenderCopy(g_renderer, g_game_tex, nullptr, &dst);
    build_filter();
    if (g_filter_tex) {
        SDL_SetTextureScaleMode(g_filter_tex, g_set.display == Display::Sharp ? SDL_ScaleModeNearest
                                                                              : SDL_ScaleModeLinear);
        SDL_RenderCopy(g_renderer, g_filter_tex, nullptr, &dst);
    }
}

const char* filter_name(int f) {
    switch (f) {
    case FilterScanlines: return T("Scanlines", "Scanlines");
    case FilterLcdGrid: return T("Grille LCD", "LCD grid");
    case FilterCrt: return T("CRT", "CRT");
    }
    return T("Aucun", "None");
}

const char* colour_name(int c) {
    switch (c) {
    case ColourLcd: return T("LCD", "LCD");
    case ColourVivid: return T("Vif", "Vivid");
    }
    return T("Brut", "Raw");
}

// ---------------------------------------------------------------- input repeat --
/* Hold-to-repeat for the menus: first step at once, then every 5 frames after 18. */
struct Repeat {
    int counter = -1;
    bool step(uint64_t buttons, uint64_t mask) {
        if (!(buttons & mask)) { counter = -1; return false; }
        ++counter;
        return counter == 0 || (counter > 18 && counter % 5 == 0);
    }
} g_rep_up, g_rep_down, g_rep_left, g_rep_right, g_rep_zl, g_rep_zr;

// ---------------------------------------------------------------- the shell --
enum Page { PageResume, PageLibrary, PageFavorites, PageSettings, PageCount };
enum class Screen { Shell, Game, Menu, Confirm };
Screen g_screen = Screen::Shell;
int g_page = PageLibrary;

std::vector<std::string> g_roms;                 // every ROM on the card
std::map<std::string, std::string> g_titles;     // file -> title shown on its card
std::vector<std::string> g_view;                 // the grid, sorted / filtered
int g_cursor = 0;
float g_scroll = 0.f;

constexpr int kRailW = 250;
constexpr int kContentX = kRailW + 28;
constexpr int kCols = 5;
constexpr int kCardW = 180;
constexpr int kCardGap = 19;
constexpr int kArtW = 160, kArtH = 152;
constexpr int kCardH = 10 + kArtH + 8 + 52 + 34;
constexpr int kRowPitch = kCardH + 18;
constexpr int kGridTop = 140;
constexpr int kGridBottom = kScreenH - 56;

/* The desktop's _titles(): a short title, unless two ROMs would then read the same. */
void compute_titles() {
    std::map<std::string, int> counts;
    for (const auto& f : g_roms) ++counts[lower(pretty(stem(f)))];
    g_titles.clear();
    for (const auto& f : g_roms) {
        const std::string p = pretty(stem(f));
        g_titles[f] = counts[lower(p)] == 1 ? p : stem(f);
    }
}

const char* sort_label(int s) {
    switch (s) {
    case SortLast: return T("Dernier joué", "Last played");
    case SortPlays: return T("Plus joué", "Most played");
    case SortTime: return T("Temps de jeu", "Play time");
    case SortAdded: return T("Ajouté récemment", "Recently added");
    default: return T("Nom", "Name");
    }
}

void arrange() {
    const std::string keep = g_cursor >= 0 && g_cursor < (int)g_view.size() ? g_view[g_cursor] : "";
    g_view.clear();
    for (const auto& f : g_roms)
        if (g_page != PageFavorites || g_lib[f].fav) g_view.push_back(f);
    auto name_less = [](const std::string& a, const std::string& b) {
        return lower(g_titles[a]) < lower(g_titles[b]);
    };
    std::stable_sort(g_view.begin(), g_view.end(), [&](const std::string& a, const std::string& b) {
        const Entry& ea = g_lib[a];
        const Entry& eb = g_lib[b];
        switch (g_set.sort) {
        case SortLast:  if (ea.last != eb.last) return ea.last > eb.last; break;
        case SortPlays: if (ea.plays != eb.plays) return ea.plays > eb.plays; break;
        case SortTime:  if (ea.seconds != eb.seconds) return ea.seconds > eb.seconds; break;
        case SortAdded: if (ea.added != eb.added) return ea.added > eb.added; break;
        default: break;
        }
        return name_less(a, b);
    });
    g_cursor = 0;
    for (size_t i = 0; i < g_view.size(); ++i)
        if (g_view[i] == keep) g_cursor = static_cast<int>(i);
}

void rescan() {
    g_roms = list_roms();
    const long long now = static_cast<long long>(std::time(nullptr));
    bool changed = false;
    for (const auto& f : g_roms) {
        Entry& e = g_lib[f];
        if (!e.added) { e.added = now; changed = true; }
    }
    if (changed) save_library();
    compute_titles();
    arrange();
    start_thumbnails(g_roms);
}

std::string last_played() {
    std::string best;
    long long when = 0;
    for (const auto& f : g_roms) {
        const Entry& e = g_lib[f];
        if (e.last > when) { when = e.last; best = f; }
    }
    return best;
}

void draw_art(const std::string& file, int x, int y, int w, int h) {
    fill_round(x, y, w, h, 8, kBgArt);
    auto it = g_covers.find(file);
    if (it != g_covers.end()) {
        SDL_Rect dst{x, y, w, h};
        SDL_RenderCopy(g_renderer, it->second, nullptr, &dst);
    } else {
        const int s = std::max(16, h / 4);        // the desktop's "◼" placeholder
        fill_round(x + w / 2 - s / 2, y + h / 2 - s / 2, s, s, 3, kPlaceholder);
    }
}

void draw_rail() {
    fill(0, 0, kRailW, kScreenH, kBgRail);
    diamond(36, 42, 9, kAccent);
    draw_text(g_font_title, "NgpCraft", 54, 22, kTextStrong);
    const char* labels[PageCount] = {T("Reprendre", "Resume"), T("Bibliothèque", "Library"),
                                     T("Favoris", "Favourites"), T("Réglages", "Settings")};
    for (int i = 0; i < PageCount; ++i) {
        const int y = 96 + i * 52;
        const bool on = i == g_page;
        if (on) fill_round(12, y, kRailW - 24, 44, 10, kAccentSoft);
        std::string label = labels[i];
        if (i == PageLibrary) label += "  (" + std::to_string(g_roms.size()) + ")";
        if (i == PageFavorites) {
            int n = 0;
            for (const auto& f : g_roms) n += g_lib[f].fav ? 1 : 0;
            label += "  (" + std::to_string(n) + ")";
        }
        draw_text(g_font, label, 30, y + 7, on ? kAccent : kText);
    }
    draw_button("L", 22, kScreenH - 104);
    draw_button("R", 62, kScreenH - 104);
    draw_text(g_font_small, T("changer de page", "switch page"), 104, kScreenH - 101, kTextDim);
    draw_text(g_font_small, std::string("NgpCraft Switch ") + kVersion, 22, kScreenH - 52, kTextDim);
}

void draw_card(const std::string& file, int x, int y, bool selected) {
    const Entry& e = g_lib[file];
    if (selected) frame_round(x - 3, y - 3, kCardW + 6, kCardH + 6, 15, 3, kAccent, kBgCardHover);
    else frame_round(x, y, kCardW, kCardH, 12, 1, kBorderCard, kBgCard);
    draw_art(file, x + (kCardW - kArtW) / 2, y + 10, kArtW, kArtH);
    static std::map<std::string, std::vector<std::string>> wrapped;   // titles never change
    auto w = wrapped.find(file);
    if (w == wrapped.end()) w = wrapped.emplace(file, wrap2(g_font_card, g_titles[file], kCardW - 16)).first;
    const std::vector<std::string>& lines = w->second;
    int ty = y + 10 + kArtH + 8;
    for (const auto& line : lines) {
        draw_text(g_font_card, line, x + kCardW / 2, ty, selected ? kTextStrong : kText, 1);
        ty += 26;
    }
    const int fy = y + kCardH - 32;
    static std::map<std::string, std::string> fitted;
    const std::string sub = subtitle(file);
    auto f = fitted.find(sub);
    if (f == fitted.end()) {
        if (fitted.size() > 400) fitted.clear();
        f = fitted.emplace(sub, ellipsize(g_font_small, sub, kCardW - 44)).first;
    }
    draw_text(g_font_small, f->second, x + 10, fy, kTextDim);
    star(static_cast<float>(x + kCardW - 20), static_cast<float>(fy + 12), 10.f,
         e.fav ? kFavOn : kFavOff, e.fav);
}

void draw_library() {
    const char* title = g_page == PageFavorites ? T("Favoris", "Favourites") : T("Bibliothèque", "Library");
    draw_text(g_font_title, title, kContentX, 22, kTextStrong);

    // The chips row: the sort, and the cover renderer's progress while it runs.
    int x = kContentX;
    const std::string chip = std::string(T("Tri : ", "Sort: ")) + sort_label(g_set.sort);
    const int cw = text_width(g_font_small, chip) + 58;
    fill_round(x, 80, cw, 38, 10, kBgGhost);
    draw_button("X", x + 8, 84);
    draw_text(g_font_small, chip, x + 46, 87, kText);
    x += cw + 14;
    if (thumbs_busy()) {
        char buf[64];
        std::snprintf(buf, sizeof(buf), T("Vignettes : %d / %d", "Covers: %d / %d"),
                      g_thumbs.done.load(), g_thumbs.total);
        draw_text(g_font_small, buf, x + 4, 87, kTextDim);
        const int bw = 160;
        fill_round(x + 4 + text_width(g_font_small, buf) + 14, 95, bw, 8, 4, kBgGhost);
        const int filled = g_thumbs.total ? bw * g_thumbs.done / g_thumbs.total : 0;
        if (filled > 0) fill_round(x + 4 + text_width(g_font_small, buf) + 14, 95, filled, 8, 4, kAccent);
    }

    const int count = static_cast<int>(g_view.size());
    if (count == 0) {
        if (g_page == PageFavorites) {
            draw_text(g_font, T("Aucun favori pour l'instant.", "No favourites yet."), 760, 280, kText, 1);
            draw_text(g_font_small, T("Appuie sur Y sur un jeu de la bibliothèque pour l'ajouter.",
                                      "Press Y on a game in the library to add it."), 760, 326, kTextDim, 1);
        } else {
            draw_text(g_font, T("Aucune ROM trouvée.", "No ROM found."), 760, 260, kText, 1);
            draw_text(g_font_small, T("Copie tes fichiers .ngp / .ngc dans :", "Copy your .ngp / .ngc files to:"),
                      760, 306, kTextDim, 1);
            draw_text(g_font, "sdmc:/switch/ngpcraft/roms/", 760, 340, kAccent, 1);
        }
        return;
    }
    // Keep the selected row in view, sliding there rather than jumping.
    const int row = g_cursor / kCols;
    const int view_h = kGridBottom - kGridTop;
    const float want_top = static_cast<float>(row * kRowPitch);
    float target = g_scroll;
    if (want_top < g_scroll) target = want_top;
    if (want_top + kRowPitch > g_scroll + view_h) target = want_top + kRowPitch - view_h;
    g_scroll += (target - g_scroll) * 0.35f;
    if (std::fabs(target - g_scroll) < 0.5f) g_scroll = target;

    SDL_Rect clip{kContentX - 10, kGridTop - 8, kScreenW - kContentX, view_h + 8};
    SDL_RenderSetClipRect(g_renderer, &clip);
    for (int i = 0; i < count; ++i) {
        const int r = i / kCols, c = i % kCols;
        const int y = kGridTop + r * kRowPitch - static_cast<int>(g_scroll);
        if (y + kCardH < kGridTop - 8 || y > kGridBottom) continue;
        draw_card(g_view[i], kContentX + c * (kCardW + kCardGap), y, i == g_cursor);
    }
    SDL_RenderSetClipRect(g_renderer, nullptr);
}

void draw_resume() {
    draw_text(g_font_title, T("Reprendre", "Resume"), kContentX, 22, kTextStrong);
    const std::string file = last_played();
    if (file.empty()) {
        draw_text(g_font, T("Aucune partie récente.", "Nothing played yet."), 760, 300, kTextDim, 1);
        return;
    }
    const int w = kArtW * 2, h = kArtH * 2;
    const int x = kContentX, y = 110;
    frame_round(x - 3, y - 3, w + 26, h + 26, 16, 3, kAccent, kBgCardHover);
    draw_art(file, x + 10, y + 10, w, h);
    const int tx = x + w + 60;
    draw_text(g_font_title, ellipsize(g_font_title, g_titles[file], kScreenW - tx - 30), tx, y + 20, kTextStrong);
    draw_text(g_font, subtitle(file), tx, y + 80, kTextDim);
    if (g_lib[file].fav) star(static_cast<float>(tx + 12), static_cast<float>(y + 140), 13.f, kFavOn);
    draw_button("A", tx, y + 190);
    draw_text(g_font, T("Reprendre la partie", "Continue playing"), tx + 44, y + 191, kText);
}

/* The settings page: sections like the desktop's categories, one card per setting. */
enum SettingRow {
    RowUiLang, RowDisplay, RowFilter, RowColour, RowSmooth,
    RowBiosFile, RowBoot, RowConsole, RowLanguage,
    RowKeysAll,
    RowKeyFirst,                                   // one row per Action, in Action order
    RowKeyLast = RowKeyFirst + ActCount - 1,
    RowKeyDefaults,
    RowRewind, RowFastSpeed, RowFastMode,
    RowLink, RowLinkHost,
    RowRegenerate,
    RowCount
};

const char* action_name(int a) {
    switch (a) {
    case ActUp: return T("Croix : haut", "D-pad: up");
    case ActDown: return T("Croix : bas", "D-pad: down");
    case ActLeft: return T("Croix : gauche", "D-pad: left");
    case ActRight: return T("Croix : droite", "D-pad: right");
    case ActA: return T("Bouton A de la NGPC", "NGPC button A");
    case ActB: return T("Bouton B de la NGPC", "NGPC button B");
    case ActOption: return T("Bouton Option de la NGPC", "NGPC Option button");
    case ActRewind: return T("Retour arrière", "Rewind");
    case ActFast: return T("Avance rapide", "Fast-forward");
    case ActSave: return T("Sauvegarder l'état", "Save state");
    case ActLoad: return T("Charger l'état", "Load state");
    }
    return "";
}

std::string button_names(uint64_t mask) {
    std::string out;
    for (const ButtonName& b : kButtonNames) {
        if (!(mask & b.bit)) continue;
        const std::string name = T(b.fr, b.en);
        if ((" / " + out + " / ").find(" / " + name + " / ") != std::string::npos) continue;
        if (!out.empty()) out += " / ";
        out += name;
    }
    return out.empty() ? std::string(T("aucune", "none")) : out;
}

/* Which action already holds this button, other than `except`; -1 if none. */
int owner_of(uint64_t bit, int except) {
    for (int a = 0; a < ActCount; ++a)
        if (a != except && (g_set.keys[a] & bit)) return a;
    return -1;
}
int g_set_cursor = 0;
float g_set_scroll = 0.f;

const char* section_of(int row) {
    switch (row) {
    case RowUiLang: return T("Affichage", "Display");
    case RowBiosFile: return T("Console", "Console");
    case RowKeysAll: return T("Touches", "Buttons");
    case RowRewind: return T("Retour arrière et avance rapide", "Rewind and fast-forward");
    case RowLink: return T("Câble link (2 joueurs en réseau)", "Link cable (2 players over the network)");
    case RowRegenerate: return T("Bibliothèque", "Library");
    default: return nullptr;
    }
}

std::string local_ip() {
#ifdef __SWITCH__
    // Asked once: nifm answers in a few ms, but this runs on every drawn frame.
    static std::string cached;
    static Uint64 asked_at = 0;
    if (!cached.empty() && SDL_GetTicks64() - asked_at < 5000) return cached;
    asked_at = SDL_GetTicks64();
    u32 ip = 0;
    if (R_SUCCEEDED(nifmInitialize(NifmServiceType_User))) {
        if (R_FAILED(nifmGetCurrentIpAddress(&ip))) ip = 0;
        nifmExit();
    }
    if (!ip) return cached = T("pas de réseau", "no network");
    struct in_addr a;
    a.s_addr = ip;
    return cached = inet_ntoa(a);
#else
    return "127.0.0.1";
#endif
}

/* The system keyboard, digits and dots: an IPv4 address (LAN or VPN). */
bool ask_address(std::string& value) {
#ifdef __SWITCH__
    SwkbdConfig kbd;
    char out[64] = {0};
    if (R_FAILED(swkbdCreate(&kbd, 0))) return false;
    swkbdConfigMakePresetDefault(&kbd);
    swkbdConfigSetType(&kbd, SwkbdType_NumPad);
    swkbdConfigSetLeftOptionalSymbolKey(&kbd, ".");
    swkbdConfigSetHeaderText(&kbd, T("Adresse de l'hôte", "Host address"));
    swkbdConfigSetGuideText(&kbd, "192.168.1.20");
    swkbdConfigSetInitialText(&kbd, value.c_str());
    swkbdConfigSetStringLenMax(&kbd, 45);
    const Result rc = swkbdShow(&kbd, out, sizeof(out));
    swkbdClose(&kbd);
    if (R_FAILED(rc) || !out[0]) return false;
    value = out;
    return true;
#else
    const char* e = std::getenv("PREVIEW_HOST");
    if (!e) return false;
    value = e;
    return true;
#endif
}

std::string bios_status() {
    switch (g_bios_kind) {
    case BiosKind::Colour: return std::string(T("BIOS officiel trouvé : Neo Geo Pocket Color (", "Official BIOS found: Neo Geo Pocket Color (")) + g_bios_name + ").";
    case BiosKind::Mono: return std::string(T("BIOS officiel trouvé : Neo Geo Pocket monochrome (", "Official BIOS found: monochrome Neo Geo Pocket (")) + g_bios_name + ").";
    case BiosKind::Unknown: return std::string(T("BIOS trouvé mais non reconnu (", "BIOS found but not recognised (")) + g_bios_name + ").";
    default: return T("Pas de BIOS officiel : le BIOS intégré sert. Mets ton bios.bin dans sdmc:/switch/ngpcraft/.",
                      "No official BIOS: the built-in one is used. Put your bios.bin in sdmc:/switch/ngpcraft/.");
    }
}

std::string row_label(int row) {
    switch (row) {
    case RowUiLang: return T("Langue de l'interface", "Interface language");
    case RowDisplay: return T("Affichage en jeu", "In-game display");
    case RowFilter: return T("Filtre d'écran", "Screen filter");
    case RowColour: return T("Couleur", "Colour");
    case RowSmooth: return T("Lissage", "Smooth scaling");
    case RowBoot: return T("Démarrage", "Power-on");
    case RowConsole: return T("Console émulée", "Emulated console");
    case RowLanguage: return T("Langue de la console", "Console language");
    case RowBiosFile: return T("Fichier BIOS", "BIOS file");
    case RowKeysAll: return T("Configurer toutes les touches", "Set every button");
    case RowKeyDefaults: return T("Touches par défaut", "Default buttons");
    case RowRewind: return T("Retour arrière", "Rewind");
    case RowFastSpeed: return T("Vitesse de l'avance rapide", "Fast-forward speed");
    case RowFastMode: return T("Bouton d'avance rapide", "Fast-forward button");
    case RowLink: return T("Câble link", "Link cable");
    case RowLinkHost: return T("Adresse de l'hôte", "Host address");
    case RowRegenerate: return T("Régénérer les vignettes", "Regenerate covers");
    }
    if (row >= RowKeyFirst && row <= RowKeyLast) return action_name(row - RowKeyFirst);
    return "";
}

std::string row_value(int row) {
    switch (row) {
    case RowUiLang:
        if (g_set.ui_lang >= 0) return kLangNames[g_set.ui_lang];
        return std::string(T("Auto (", "Auto (")) + kLangNames[g_system_lang] + ")";
    case RowFilter: return filter_name(g_set.filter);
    case RowColour: return colour_name(g_set.colour);
    case RowSmooth: return g_set.smooth ? T("Activé", "On") : T("Désactivé", "Off");
    case RowDisplay:
        return g_set.display == Display::Full ? T("Plein écran", "Full height")
                                              : std::string(T("Pixels nets ", "Sharp pixels ")) + g_sym.times + "4";
    case RowBoot:
        return g_set.bios_boot ? T("Par le BIOS (logo SNK)", "Through the BIOS (SNK logo)") : T("Rapide", "Quick");
    case RowConsole:
        return g_set.console == ConsoleMono ? T("NGP monochrome", "Monochrome NGP")
             : g_set.console == ConsoleColour ? T("NGP Color", "NGP Color") : T("Auto (suit le BIOS)", "Auto (follows the BIOS)");
    case RowLanguage: return g_set.japanese ? T("Japonais", "Japanese") : T("Anglais", "English");
    case RowBiosFile:
        return g_bios_name.empty() ? std::string(T("aucun (BIOS intégré)", "none (built-in BIOS)")) : g_bios_name;
    case RowRewind: return g_set.rewind ? T("Activé", "On") : T("Désactivé", "Off");
    case RowFastSpeed: return g_sym.times + std::to_string(g_set.fast_speed);
    case RowFastMode: return g_set.fast_toggle ? T("Appuyer pour basculer", "Press to toggle") : T("Maintenir", "Hold");
    case RowLink:
        return g_set.link == LinkHost ? T("Héberger", "Host") : g_set.link == LinkJoin ? T("Rejoindre", "Join") : T("Débranché", "Unplugged");
    case RowLinkHost: return g_set.link_host.empty() ? T("(à saisir)", "(not set)") : g_set.link_host;
    default: break;
    }
    if (row >= RowKeyFirst && row <= RowKeyLast) return button_names(g_set.keys[row - RowKeyFirst]);
    return "";
}

bool row_is_action(int row) {
    return row == RowKeyDefaults || row == RowLinkHost || row == RowRegenerate || row == RowBiosFile ||
           row == RowKeysAll || (row >= RowKeyFirst && row <= RowKeyLast);
}

std::string row_hint(int row) {
    switch (row) {
    case RowUiLang: return T("Auto suit la langue choisie dans les paramètres de la Switch.",
                             "Auto follows the language set in the Switch's settings.");
    case RowFilter: return T("Comme la version PC. Aussi dans le menu du jeu (−).",
                             "As in the PC version. Also in the game menu (−).");
    case RowColour: return T("LCD : plus doux, comme l'écran de la console. Vif : plus éclatant, pour une télé.",
                             "LCD: softer, like the handheld's screen. Vivid: punchier, for a TV.");
    case RowSmooth: return T("Adoucit les pixels au lieu de les garder carrés.",
                             "Softens the pixels instead of keeping them square.");
    case RowDisplay: return T("Plein écran remplit la hauteur ; pixels nets garde des pixels entiers.",
                              "Full height fills the screen; sharp pixels keeps whole pixels.");
    case RowBoot:
        if (g_bios_kind == BiosKind::None)
            return T("Le démarrage par le BIOS demande ton BIOS officiel (bios.bin).",
                     "Booting through the BIOS needs your official BIOS (bios.bin).");
        return bios_status() + T(" Pris en compte au prochain lancement.", " Applies at the next launch.");
    case RowConsole: return T("Auto prend la console de ton BIOS. Monochrome = la toute première NGP.",
                              "Auto takes your BIOS's console. Monochrome = the very first NGP.");
    case RowLanguage: return T("Ce que le BIOS annonce au jeu (en démarrage BIOS, c'est le réglage du BIOS).",
                               "What the BIOS tells the game (when booting the BIOS, its own setting wins).");
    case RowBiosFile:
        if (g_set.bios_path.empty())
            return T("A : choisir le fichier sur la carte SD, quel que soit son nom.",
                     "A: pick the file on the SD card, whatever its name.");
        return bios_status() + T("  X : oublier ce choix.", "  X: forget this choice.");
    case RowKeysAll: return T("Demande chaque touche l'une après l'autre.  − : passer.  Maintenir − : annuler.",
                              "Asks for each button in turn.  −: skip.  Hold −: cancel.");
    case RowKeyDefaults: return T("A de la NGPC sur B / Y, B sur A / X, Option sur +, ZL retour arrière, ZR avance rapide.",
                                  "NGPC A on B / Y, B on A / X, Option on +, ZL rewind, ZR fast-forward.");
    case RowRewind: return T("Garde les 20 dernières secondes. Coupé quand le câble link est branché.",
                             "Keeps the last 20 seconds. Off while the link cable is connected.");
    case RowFastSpeed: return T("Combien d'images de jeu par image affichée.", "Game frames per frame shown.");
    case RowFastMode: return T("Maintenir : tant que la touche est enfoncée. Basculer : un appui allume, un autre éteint.",
                               "Hold: while the button is down. Toggle: one press on, another off.");
    case RowLink:
        return std::string(T("Ton adresse : ", "Your address: ")) + local_ip() + T("  (port 7788). Compatible avec la version PC.",
                                                                                  "  (port 7788). Plays with the PC version.");
    case RowLinkHost: return T("Pour Rejoindre : l'adresse affichée chez celui qui héberge.",
                               "For Join: the address shown on the hosting side.");
    case RowRegenerate: return T("Efface le cache et refait chaque vignette. Tes images de covers/ restent.",
                                 "Clears the cache and renders every cover again. Your covers/ images stay.");
    }
    if (row >= RowKeyFirst && row <= RowKeyLast) {
        const int a = row - RowKeyFirst;
        if (a == ActLoad) return T("A : changer. Une confirmation est demandée avant de charger.",
                                   "A: change. Loading asks for confirmation first.");
        if (a == ActSave) return T("A : changer. Agit sur l'emplacement choisi dans le menu (−).",
                                   "A: change. Uses the slot chosen in the menu (−).");
        return T("A : changer, puis appuie sur la touche voulue.", "A: change, then press the button you want.");
    }
    return "";
}

constexpr int kSetRowH = 80, kSetRowGap = 10, kSetHeaderH = 46, kSetTop = 92;

int row_y(int row) {     // in page coordinates, before scrolling
    int y = 0;
    for (int i = 0; i <= row; ++i) {
        if (section_of(i)) y += kSetHeaderH;
        if (i < row) y += kSetRowH + kSetRowGap;
    }
    return y;
}

void draw_settings() {
    draw_text(g_font_title, T("Réglages", "Settings"), kContentX, 22, kTextStrong);
    const int view_h = kGridBottom - kSetTop;
    const float want = static_cast<float>(row_y(g_set_cursor));
    float target = g_set_scroll;
    if (want - kSetHeaderH < g_set_scroll) target = std::max(0.f, want - kSetHeaderH);
    if (want + kSetRowH > g_set_scroll + view_h) target = want + kSetRowH - view_h;
    g_set_scroll += (target - g_set_scroll) * 0.35f;
    if (std::fabs(target - g_set_scroll) < 0.5f) g_set_scroll = target;

    SDL_Rect clip{kContentX - 10, kSetTop - 6, kScreenW - kContentX, view_h + 6};
    SDL_RenderSetClipRect(g_renderer, &clip);
    const int w = kScreenW - kContentX - 40;
    for (int i = 0; i < RowCount; ++i) {
        const int y = kSetTop + row_y(i) - static_cast<int>(g_set_scroll);
        if (const char* sec = section_of(i))
            draw_text(g_font_small, sec, kContentX + 4, y - kSetHeaderH + 12, kAccent);
        if (y + kSetRowH < kSetTop - 6 || y > kGridBottom) continue;
        const bool on = i == g_set_cursor;
        if (on) frame_round(kContentX - 3, y - 3, w + 6, kSetRowH + 6, 14, 3, kAccent, kBgCardHover);
        else frame_round(kContentX, y, w, kSetRowH, 12, 1, kBorderCard, kBgCard);
        draw_text(g_font, row_label(i), kContentX + 22, y + 10, on ? kTextStrong : kText);
        draw_text(g_font_small, ellipsize(g_font_small, row_hint(i), w - 44), kContentX + 22, y + 46, kTextDim);
        const std::string value = row_value(i);
        if (row_is_action(i)) {
            int right = kContentX + w - 22;
            if (on) { draw_button("A", right - 30, y + 12); right -= 44; }
            if (!value.empty()) draw_text(g_font, value, right, y + 10, on ? kAccent : kText, 2);
        } else if (!value.empty()) {
            draw_text(g_font, g_sym.lt + "  " + value + "  " + g_sym.gt, kContentX + w - 22, y + 10,
                      on ? kAccent : kText, 2);
        }
    }
    SDL_RenderSetClipRect(g_renderer, nullptr);
}

void regenerate_covers();
void apply_language();
void open_browser();
void start_capture_all();
void start_capture_one(int action);

/* One step of a setting: dir = -1 / +1 (left / right), 0 = A. */
void change_setting(int row, int dir) {
    const int step = dir == 0 ? 1 : dir;
    auto cycle = [step](int v, int n) { return ((v + step) % n + n) % n; };
    switch (row) {
    case RowUiLang:
        g_set.ui_lang = cycle(g_set.ui_lang + 1, LangCount + 1) - 1;
        save_settings();
        apply_language();
        return;
    case RowDisplay:
        g_set.display = g_set.display == Display::Full ? Display::Sharp : Display::Full;
        break;
    case RowFilter: g_set.filter = cycle(g_set.filter, FilterCount); break;
    case RowColour: g_set.colour = cycle(g_set.colour, ColourCount); break;
    case RowSmooth: g_set.smooth = !g_set.smooth; break;
    case RowBoot:
        if (g_bios_kind == BiosKind::None) {
            g_set.bios_boot = false;
            toast(T("Il faut ton BIOS officiel : sdmc:/switch/ngpcraft/bios.bin",
                    "Needs your official BIOS: sdmc:/switch/ngpcraft/bios.bin"));
            return;
        }
        g_set.bios_boot = !g_set.bios_boot;
        break;
    case RowConsole:
        g_set.console = cycle(g_set.console, 3);
        break;
    case RowLanguage:
        g_set.japanese = !g_set.japanese;
        break;
    case RowBiosFile:
        if (dir != 0) return;
        open_browser();
        return;
    case RowKeysAll:
        if (dir != 0) return;
        start_capture_all();
        return;
    case RowKeyDefaults:
        if (dir != 0) return;
        std::memcpy(g_set.keys, kDefaultKeys, sizeof(g_set.keys));
        toast(T("Touches remises par défaut", "Buttons back to default"));
        break;
    case RowRewind:
        g_set.rewind = !g_set.rewind;
        if (!g_set.rewind) rewind_release_memory();
        break;
    case RowFastSpeed: {
        int i = 0;
        while (i < 4 && kFastSpeeds[i] != g_set.fast_speed) ++i;
        g_set.fast_speed = kFastSpeeds[cycle(i, 5)];
        break;
    }
    case RowFastMode:
        g_set.fast_toggle = !g_set.fast_toggle;
        break;
    case RowLink:
        g_set.link = cycle(g_set.link, 3);
        save_link_config();
        if (g_set.link == LinkJoin && g_set.link_host.empty())
            toast(T("Saisis l'adresse de l'hôte juste en dessous", "Enter the host's address just below"));
        break;
    case RowLinkHost:
        if (dir != 0) return;
        if (!ask_address(g_set.link_host)) return;
        save_link_config();
        break;
    case RowRegenerate:
        if (dir != 0) return;
        regenerate_covers();
        return;
    default:
        if (row >= RowKeyFirst && row <= RowKeyLast && dir == 0) start_capture_one(row - RowKeyFirst);
        return;
    }
    g_options_dirty = true;
    save_settings();
}

// ---------------------------------------------------------------- BIOS file browser --
/* Any file on the SD card, whatever its name: the BIOS is recognised by its size and
 * content, never by its name. */
struct BrowserEntry { std::string name; bool dir; long long size; };
struct FileBrowser {
    bool active = false;
    std::string dir;
    std::vector<BrowserEntry> entries;
    int cursor = 0;
    float scroll = 0.f;
} g_fb;

std::string join_dir(const std::string& dir, const std::string& name) {
    return (!dir.empty() && dir.back() == '/') ? dir + name : dir + "/" + name;
}

std::string parent_dir(const std::string& dir) {
    if (dir == kBrowseRoot) return dir;
    std::string d = dir;
    if (!d.empty() && d.back() == '/') d.pop_back();
    const size_t slash = d.find_last_of('/');
    if (slash == std::string::npos) return kBrowseRoot;
    std::string up = d.substr(0, slash + 1);
    if (up.size() <= std::strlen(kBrowseRoot)) return kBrowseRoot;
    up.pop_back();
    return up;
}

bool browse(const std::string& dir, const std::string& select = "") {
    DIR* d = opendir(dir.c_str());
    if (!d) return false;
    std::vector<BrowserEntry> entries;
    while (dirent* e = readdir(d)) {
        const std::string name = e->d_name;
        if (name == "." || name == "..") continue;
        struct stat st;
        if (stat(join_dir(dir, name).c_str(), &st) != 0) continue;
        entries.push_back({name, S_ISDIR(st.st_mode), static_cast<long long>(st.st_size)});
    }
    closedir(d);
    std::sort(entries.begin(), entries.end(), [](const BrowserEntry& a, const BrowserEntry& b) {
        if (a.dir != b.dir) return a.dir;
        return lower(a.name) < lower(b.name);
    });
    g_fb.dir = dir;
    g_fb.entries = std::move(entries);
    g_fb.cursor = 0;
    g_fb.scroll = 0.f;
    for (size_t i = 0; i < g_fb.entries.size(); ++i)
        if (g_fb.entries[i].name == select) g_fb.cursor = static_cast<int>(i);
    return true;
}

void open_browser() {
    std::string start = kBaseDir, select;
    if (!g_bios_source.empty()) {
        const size_t slash = g_bios_source.find_last_of('/');
        if (slash != std::string::npos) {
            start = g_bios_source.substr(0, slash);
            select = g_bios_source.substr(slash + 1);
        }
    }
    if (!browse(start, select) && !browse(kBaseDir) && !browse(kBrowseRoot)) {
        toast(T("Carte SD illisible", "Cannot read the SD card"));
        return;
    }
    g_fb.active = true;
}

void choose_bios(const std::string& path) {
    std::vector<uint8_t> data;
    if (!read_file(path, data)) { toast(T("Lecture impossible", "Cannot read this file")); return; }
    if (data.size() != 65536) {
        toast(T("Pas un BIOS NGPC : il fait exactement 64 Kio", "Not an NGPC BIOS: it is exactly 64 KiB"));
        return;
    }
    g_set.bios_path = path;
    save_settings();
    find_bios();
    g_options_dirty = true;
    g_fb.active = false;
    toast(g_bios_kind == BiosKind::Colour ? T("BIOS choisi : Neo Geo Pocket Color", "BIOS chosen: Neo Geo Pocket Color")
          : g_bios_kind == BiosKind::Mono ? T("BIOS choisi : NGP monochrome", "BIOS chosen: monochrome NGP")
          : T("BIOS non reconnu, utilisé quand même", "BIOS not recognised, used anyway"));
}

void update_browser(uint64_t down, uint64_t held) {
    const int n = static_cast<int>(g_fb.entries.size());
    if (g_rep_up.step(held, HidNpadButton_AnyUp) && n) g_fb.cursor = (g_fb.cursor + n - 1) % n;
    if (g_rep_down.step(held, HidNpadButton_AnyDown) && n) g_fb.cursor = (g_fb.cursor + 1) % n;
    if (g_rep_left.step(held, HidNpadButton_AnyLeft) && n) g_fb.cursor = std::max(0, g_fb.cursor - 10);
    if (g_rep_right.step(held, HidNpadButton_AnyRight) && n) g_fb.cursor = std::min(n - 1, g_fb.cursor + 10);
    if (down & HidNpadButton_X) { g_fb.active = false; return; }
    if (down & HidNpadButton_B) {
        if (g_fb.dir == kBrowseRoot) { g_fb.active = false; return; }
        const std::string here = g_fb.dir;
        browse(parent_dir(here), base_name(here));
        return;
    }
    if ((down & HidNpadButton_A) && n) {
        const BrowserEntry e = g_fb.entries[g_fb.cursor];
        if (!e.dir) choose_bios(join_dir(g_fb.dir, e.name));
        else if (!browse(join_dir(g_fb.dir, e.name))) toast(T("Dossier illisible", "Cannot open this folder"));
    }
}

void draw_browser() {
    fill(kRailW, 0, kScreenW - kRailW, kScreenH, kBgWindow);
    draw_text(g_font_title, T("Choisir le fichier BIOS", "Pick the BIOS file"), kContentX, 22, kTextStrong);
    draw_text(g_font_small, ellipsize(g_font_small, g_fb.dir, kScreenW - kContentX - 40), kContentX, 72, kAccent);
    const int top = 110, row_h = 46, view_h = kGridBottom - top;
    const int n = static_cast<int>(g_fb.entries.size());
    if (n == 0) draw_text(g_font, T("Dossier vide", "Empty folder"), kContentX, top + 10, kTextDim);
    const float want = static_cast<float>(g_fb.cursor * row_h);
    float target = g_fb.scroll;
    if (want < g_fb.scroll) target = want;
    if (want + row_h > g_fb.scroll + view_h) target = want + row_h - view_h;
    g_fb.scroll += (target - g_fb.scroll) * 0.4f;
    if (std::fabs(target - g_fb.scroll) < 0.5f) g_fb.scroll = target;
    SDL_Rect clip{kRailW, top - 4, kScreenW - kRailW, view_h + 4};
    SDL_RenderSetClipRect(g_renderer, &clip);
    const int w = kScreenW - kContentX - 40;
    for (int i = 0; i < n; ++i) {
        const int y = top + i * row_h - static_cast<int>(g_fb.scroll);
        if (y + row_h < top - 4 || y > kGridBottom) continue;
        const BrowserEntry& e = g_fb.entries[i];
        const bool on = i == g_fb.cursor;
        const bool candidate = !e.dir && e.size == 65536;
        if (on) fill_round(kContentX - 8, y - 2, w + 16, row_h - 4, 10, kAccentSoft);
        if (e.dir) {                                   // a small folder
            fill_round(kContentX + 4, y + 8, 13, 8, 2, on ? kAccent : kTextDim);
            fill_round(kContentX + 4, y + 12, 28, 19, 3, on ? kAccent : kTextDim);
        } else {                                       // a sheet
            fill_round(kContentX + 9, y + 6, 18, 25, 3, candidate ? kFavOn : kPlaceholder);
        }
        draw_text(g_font, ellipsize(g_font, e.name, w - 300), kContentX + 46, y + 3,
                  on ? kAccent : candidate ? kTextStrong : kText);
        if (!e.dir) {
            char size[48];
            if (e.size >= 1024 * 1024) std::snprintf(size, sizeof(size), T("%.1f Mio", "%.1f MiB"), e.size / 1048576.0);
            else std::snprintf(size, sizeof(size), T("%lld Kio", "%lld KiB"), (e.size + 1023) / 1024);
            std::string label = size;
            if (candidate) label = std::string(T("BIOS possible  ", "possible BIOS  ")) + g_sym.dot + "  " + label;
            draw_text(g_font_small, label, kContentX + w, y + 9, candidate ? kFavOn : kTextDim, 2);
        }
    }
    SDL_RenderSetClipRect(g_renderer, nullptr);
}

// ---------------------------------------------------------------- button capture --
/* "Press the button for ...": one action, or every action in turn. The full run starts
 * from an EMPTY map (the old one kept for a cancel), so a button already given to an
 * earlier action is refused rather than silently moved. −: skip (keeps the old button if
 * it is still free); hold −: cancel everything. − itself is never assignable. */
constexpr int kCancelHold = 45;
struct Capture {
    bool active = false;
    bool sequence = false;
    std::vector<int> order;
    size_t pos = 0;
    bool wait_release = true;
    int minus_frames = 0;
    uint64_t backup[ActCount];
} g_cap;

void capture_begin(const std::vector<int>& order, bool sequence) {
    g_cap.active = true;
    g_cap.sequence = sequence;
    g_cap.order = order;
    g_cap.pos = 0;
    g_cap.wait_release = true;
    g_cap.minus_frames = 0;
    std::memcpy(g_cap.backup, g_set.keys, sizeof(g_set.keys));
    if (sequence) std::memset(g_set.keys, 0, sizeof(g_set.keys));
}

void start_capture_all() {
    std::vector<int> order;
    for (int a = 0; a < ActCount; ++a) order.push_back(a);
    capture_begin(order, true);
}

void start_capture_one(int action) { capture_begin({action}, false); }

void capture_next() {
    g_cap.wait_release = true;
    if (++g_cap.pos < g_cap.order.size()) return;
    g_cap.active = false;
    save_settings();
    log_line("buttons saved\n");
    toast(T("Touches enregistrées", "Buttons saved"));
}

void update_capture(uint64_t down, uint64_t held) {
    const int act = g_cap.order[g_cap.pos];
    if (held & HidNpadButton_Minus) {
        if (++g_cap.minus_frames == kCancelHold) {
            std::memcpy(g_set.keys, g_cap.backup, sizeof(g_set.keys));
            g_cap.active = false;
            toast(T("Configuration annulée", "Cancelled"));
        }
        return;
    }
    if (g_cap.minus_frames > 0) {                       // − released
        const bool short_press = g_cap.minus_frames < kCancelHold;
        g_cap.minus_frames = 0;
        if (!short_press) return;                       // that was the cancel
        uint64_t keep = g_cap.backup[act];              // skip: the old button, if still free
        for (int a = 0; a < ActCount; ++a)
            if (a != act) keep &= ~g_set.keys[a];
        g_set.keys[act] = keep;
        capture_next();
        return;
    }
    if (g_cap.wait_release) {
        if (!(held & capturable_mask())) g_cap.wait_release = false;
        return;
    }
    const uint64_t pressed = down & capturable_mask();
    if (!pressed) return;
    const uint64_t bit = pressed & (~pressed + 1);     // one button: the lowest bit
    const int other = owner_of(bit, act);
    if (other >= 0) {
        if (g_cap.sequence) {
            toast(std::string(T("Déjà prise par : ", "Already used by: ")) + action_name(other));
            g_cap.wait_release = true;
            return;
        }
        g_set.keys[other] &= ~bit;
        toast(std::string(T("Retirée de : ", "Taken from: ")) + action_name(other));
    }
    g_set.keys[act] = bit;
    capture_next();
}

void draw_capture() {
    fill(0, 0, kScreenW, kScreenH, Rgb{0, 0, 0}, 190);
    const int pw = 720, ph = 340, px = (kScreenW - pw) / 2, py = (kScreenH - ph) / 2;
    frame_round(px, py, pw, ph, 16, 1, kBorderCard, kBgMenu);
    const int act = g_cap.order[g_cap.pos];
    char head[96];
    if (g_cap.sequence)
        std::snprintf(head, sizeof(head), T("Configuration des touches  (%d / %d)", "Setting the buttons  (%d / %d)"),
                      static_cast<int>(g_cap.pos) + 1, static_cast<int>(g_cap.order.size()));
    else
        std::snprintf(head, sizeof(head), "%s", T("Nouvelle touche", "New button"));
    draw_text(g_font_small, head, kScreenW / 2, py + 22, kTextDim, 1);
    draw_text(g_font, T("Appuie sur la touche pour :", "Press the button for:"), kScreenW / 2, py + 66, kText, 1);
    draw_text(g_font_title, action_name(act), kScreenW / 2, py + 106, kAccent, 1);
    draw_text(g_font_small, std::string(T("Avant : ", "Before: ")) + button_names(g_cap.backup[act]),
              kScreenW / 2, py + 166, kTextDim, 1);
    if (g_cap.wait_release)
        draw_text(g_font_small, T("(relâche les touches)", "(release the buttons)"), kScreenW / 2, py + 198, kTextDim, 1);
    if (g_cap.minus_frames > 0) {
        fill_round(kScreenW / 2 - 150, py + 236, 300, 8, 4, kBgGhost);
        fill_round(kScreenW / 2 - 150, py + 236, 300 * std::min(g_cap.minus_frames, kCancelHold) / kCancelHold,
                   8, 4, kAccent);
    }
    draw_hints({{"−", T("Passer", "Skip")}, {"−", T("Maintenir : annuler", "Hold: cancel")}},
               px + pw - 24, py + ph - 50);
}

void draw_shell() {
    fill(0, 0, kScreenW, kScreenH, kBgWindow);
    draw_rail();
    switch (g_page) {
    case PageResume: draw_resume(); break;
    case PageSettings: draw_settings(); break;
    default: draw_library(); break;
    }
    if (g_fb.active) {
        draw_browser();
        draw_hints({{"A", T("Ouvrir / choisir", "Open / pick")}, {"B", T("Dossier parent", "Up")},
                    {"X", T("Fermer", "Close")}}, kScreenW - 28, kScreenH - 44);
        return;
    }
    if (g_cap.active) { draw_capture(); return; }
    // Hint bar.
    std::vector<std::pair<const char*, std::string>> hints;
    if (g_page == PageSettings && g_set_cursor == RowBiosFile && !g_set.bios_path.empty()) {
        hints.push_back({"A", T("Choisir", "Pick")});
        hints.push_back({"X", T("Oublier", "Forget")});
    } else if (g_page == PageLibrary || g_page == PageFavorites) {
        if (!g_view.empty()) {
            hints.push_back({"A", T("Jouer", "Play")});
            hints.push_back({"Y", T("Favori", "Favourite")});
        }
        hints.push_back({"X", T("Trier", "Sort")});
    } else if (g_page == PageResume) {
        hints.push_back({"A", T("Reprendre", "Resume")});
    } else {
        hints.push_back({"A", T("Changer", "Change")});
    }
    hints.push_back({"+", T("Quitter", "Quit")});
    draw_hints(hints, kScreenW - 28, kScreenH - 44);
}

void change_page(int delta) {
    g_page = (g_page + delta + PageCount) % PageCount;
    if (g_page == PageLibrary || g_page == PageFavorites) { arrange(); g_scroll = 0; }
}

void launch(const std::string& file, uint64_t held) {
    if (start_game(file)) { g_screen = Screen::Game; block_held_buttons(held); }
    else start_thumbnails(g_roms);
}

/* Returns false when the program should quit. */
bool update_shell(uint64_t down, uint64_t held) {
    if (g_cap.active) { update_capture(down, held); return true; }
    if (g_fb.active) { update_browser(down, held); return true; }
    if (down & HidNpadButton_Plus) return false;
    if (down & HidNpadButton_L) change_page(-1);
    if (down & HidNpadButton_R) change_page(+1);
    const bool up = g_rep_up.step(held, HidNpadButton_AnyUp);
    const bool dn = g_rep_down.step(held, HidNpadButton_AnyDown);
    const bool lf = g_rep_left.step(held, HidNpadButton_AnyLeft);
    const bool rt = g_rep_right.step(held, HidNpadButton_AnyRight);
    const bool pgup = g_rep_zl.step(held, HidNpadButton_ZL);
    const bool pgdn = g_rep_zr.step(held, HidNpadButton_ZR);

    if (g_page == PageLibrary || g_page == PageFavorites) {
        const int count = static_cast<int>(g_view.size());
        if (down & HidNpadButton_X) {
            g_set.sort = (g_set.sort + 1) % SortCount;
            save_settings();
            arrange();
            toast(std::string(T("Tri : ", "Sort: ")) + sort_label(g_set.sort));
        }
        if (count == 0) return true;
        if (lf && g_cursor > 0) --g_cursor;
        if (rt && g_cursor < count - 1) ++g_cursor;
        if (up && g_cursor >= kCols) g_cursor -= kCols;
        if (dn) g_cursor = std::min(count - 1, g_cursor + kCols);
        if (pgup) g_cursor = std::max(0, g_cursor - kCols * 2);
        if (pgdn) g_cursor = std::min(count - 1, g_cursor + kCols * 2);
        if (down & HidNpadButton_Y) {
            Entry& e = g_lib[g_view[g_cursor]];
            e.fav = !e.fav;
            save_library();
            if (g_page == PageFavorites) arrange();
        }
        if ((down & HidNpadButton_A) && g_cursor < (int)g_view.size()) launch(g_view[g_cursor], held);
    } else if (g_page == PageResume) {
        const std::string file = last_played();
        if ((down & HidNpadButton_A) && !file.empty()) launch(file, held);
    } else if (g_page == PageSettings) {
        if (up) g_set_cursor = (g_set_cursor + RowCount - 1) % RowCount;
        if (dn) g_set_cursor = (g_set_cursor + 1) % RowCount;
        if (lf) change_setting(g_set_cursor, -1);
        else if (rt) change_setting(g_set_cursor, +1);
        else if (down & HidNpadButton_A) change_setting(g_set_cursor, 0);
        else if ((down & HidNpadButton_X) && g_set_cursor == RowBiosFile && !g_set.bios_path.empty()) {
            g_set.bios_path.clear();
            save_settings();
            find_bios();
            g_options_dirty = true;
            toast(T("Choix du BIOS oublié", "BIOS choice forgotten"));
        }
    }
    return true;
}

void regenerate_covers() {
    stop_thumbnails();
    {
        std::lock_guard<std::mutex> lock(g_thumbs.mx);      // the old run's leftovers
        for (ThumbResult& r : g_thumbs.ready) if (r.surface) SDL_FreeSurface(r.surface);
        g_thumbs.ready.clear();
    }
    for (const auto& f : g_roms) std::remove(thumb_path(f).c_str());
    clear_covers();
    start_thumbnails(g_roms);
    toast(T("Vignettes en cours de régénération", "Rendering covers again"));
}

// ---------------------------------------------------------------- in-game menu --
enum MenuItem { M_RESUME, M_SAVE, M_LOAD, M_SLOT, M_DISPLAY, M_FILTER, M_RESET, M_QUIT, M_COUNT };
int g_menu_cursor = 0;

void open_menu() {
    g_screen = Screen::Menu;
    g_menu_cursor = 0;
    if (g_audio) SDL_PauseAudioDevice(g_audio, 1);
    flush_save();
    bank_playtime();
}

uint64_t g_menu_held = 0;     // the pad as update_menu last saw it

void close_menu() {
    g_screen = Screen::Game;
    block_held_buttons(g_menu_held);
    audio_restart();
}

// ---------------------------------------------------------------- load confirmation --
/* Loading a state throws away the game in progress, so it asks first, from the hotkey
 * and from the menu alike, and says when that state was saved. */
struct Confirm { int slot = 1; Screen back = Screen::Game; std::string when; } g_confirm;

void open_load_confirm(int slot, Screen back) {
    struct stat st;
    if (stat(state_path(slot).c_str(), &st) != 0) {
        char msg[64];
        std::snprintf(msg, sizeof(msg), T("Emplacement %d vide", "Slot %d is empty"), slot);
        toast(msg);
        return;
    }
    char when[64] = {0};
    const time_t t = st.st_mtime;
    if (const std::tm* tm = std::localtime(&t))
        std::strftime(when, sizeof(when), T("Sauvegardé le %d/%m/%Y à %H:%M", "Saved %Y-%m-%d %H:%M"), tm);
    g_confirm.slot = slot;
    g_confirm.back = back;
    g_confirm.when = when;
    if (back == Screen::Game && g_audio) SDL_PauseAudioDevice(g_audio, 1);
    g_screen = Screen::Confirm;
}

void update_confirm(uint64_t down, uint64_t held) {
    g_menu_held = held;
    if (down & HidNpadButton_A) {
        load_state(g_confirm.slot);
        close_menu();                         // back to the game, held buttons masked
    } else if (down & (HidNpadButton_B | HidNpadButton_Minus)) {
        if (g_confirm.back == Screen::Menu) g_screen = Screen::Menu;
        else close_menu();
    }
}

void draw_confirm() {
    draw_game();
    fill(0, 0, kScreenW, kScreenH, Rgb{0, 0, 0}, 170);
    const int pw = 640, ph = 250, px = (kScreenW - pw) / 2, py = (kScreenH - ph) / 2;
    frame_round(px, py, pw, ph, 16, 1, kBorderCard, kBgMenu);
    char head[64];
    std::snprintf(head, sizeof(head), T("Charger l'état %d ?", "Load state %d?"), g_confirm.slot);
    draw_text(g_font_title, head, kScreenW / 2, py + 24, kTextStrong, 1);
    draw_text(g_font_small, g_confirm.when, kScreenW / 2, py + 80, kAccent, 1);
    draw_text(g_font_small, T("La partie en cours sera remplacée par cet état.",
                              "The game in progress will be replaced by this state."),
              kScreenW / 2, py + 112, kTextDim, 1);
    draw_hints({{"A", T("Charger", "Load")}, {"B", T("Annuler", "Cancel")}}, px + pw - 24, py + ph - 52);
}

void update_menu(uint64_t down, uint64_t held) {
    g_menu_held = held;
    if (g_rep_up.step(held, HidNpadButton_AnyUp)) g_menu_cursor = (g_menu_cursor + M_COUNT - 1) % M_COUNT;
    if (g_rep_down.step(held, HidNpadButton_AnyDown)) g_menu_cursor = (g_menu_cursor + 1) % M_COUNT;
    const bool left = g_rep_left.step(held, HidNpadButton_AnyLeft);
    const bool right = g_rep_right.step(held, HidNpadButton_AnyRight);
    const bool press = (down & HidNpadButton_A) != 0;

    if (down & (HidNpadButton_B | HidNpadButton_Minus)) { close_menu(); return; }

    switch (g_menu_cursor) {
    case M_RESUME: if (press) close_menu(); break;
    case M_SAVE:   if (press) { save_state(g_set.slot); close_menu(); } break;
    case M_LOAD:   if (press) open_load_confirm(g_set.slot, Screen::Menu); break;
    case M_SLOT:
        if (left)  g_set.slot = g_set.slot == 1 ? kSlots : g_set.slot - 1;
        if (right || press) g_set.slot = g_set.slot == kSlots ? 1 : g_set.slot + 1;
        if (left || right || press) save_settings();
        break;
    case M_DISPLAY:
        if (left || right || press) {
            g_set.display = g_set.display == Display::Full ? Display::Sharp : Display::Full;
            save_settings();
        }
        break;
    case M_FILTER:
        if (left) g_set.filter = (g_set.filter + FilterCount - 1) % FilterCount;
        if (right || press) g_set.filter = (g_set.filter + 1) % FilterCount;
        if (left || right || press) save_settings();
        break;
    case M_RESET:  if (press) { retro_reset(); rewind_reset(); close_menu(); } break;
    case M_QUIT:
        if (press) {
            stop_game();
            g_screen = Screen::Shell;
            arrange();
            start_thumbnails(g_roms);
        }
        break;
    }
}

void draw_menu() {
    draw_game();
    fill(0, 0, kScreenW, kScreenH, Rgb{0, 0, 0}, 170);
    const int panel_w = 640, panel_h = 96 + M_COUNT * 54 + 60;
    const int px = (kScreenW - panel_w) / 2, py = (kScreenH - panel_h) / 2;
    frame_round(px, py, panel_w, panel_h, 16, 1, kBorderCard, kBgMenu);
    draw_text(g_font_title, ellipsize(g_font_title, g_titles.count(g_game.file) ? g_titles[g_game.file] : g_game.name,
                                      panel_w - 60),
              kScreenW / 2, py + 18, kTextStrong, 1);

    char slot[64], save[64], load[64];
    std::snprintf(slot, sizeof(slot), T("Emplacement :  %s %d %s", "Slot:  %s %d %s"),
                  g_sym.lt.c_str(), g_set.slot, g_sym.gt.c_str());
    std::snprintf(save, sizeof(save), T("Sauvegarder l'état %d", "Save state %d"), g_set.slot);
    std::snprintf(load, sizeof(load), T("Charger l'état %d", "Load state %d"), g_set.slot);
    const std::string display = std::string(T("Affichage :  ", "Display:  ")) + g_sym.lt + " " +
        (g_set.display == Display::Full ? std::string(T("plein écran", "full height"))
                                        : std::string(T("pixels nets ", "sharp pixels ")) + g_sym.times + "4") +
        " " + g_sym.gt;
    const std::string filter = std::string(T("Filtre :  ", "Filter:  ")) + g_sym.lt + " " +
        filter_name(g_set.filter) + " " + g_sym.gt;
    const std::string items[M_COUNT] = {
        T("Reprendre", "Resume"), save, load, slot, display, filter,
        T("Redémarrer le jeu", "Restart the game"), T("Retour à la bibliothèque", "Back to the library")};
    for (int i = 0; i < M_COUNT; ++i) {
        const int y = py + 86 + i * 54;
        const bool on = i == g_menu_cursor;
        if (on) fill_round(px + 18, y - 6, panel_w - 36, 46, 10, kAccentSoft);
        draw_text(g_font, items[i], kScreenW / 2, y, on ? kAccent : kText, 1);
    }
    draw_hints({{"A", T("Choisir", "Select")}, {"B", T("Retour au jeu", "Back to game")}},
               px + panel_w - 24, py + panel_h - 46);
}

// ---------------------------------------------------------------- one game frame --
bool g_rewinding = false, g_fast = false;

/* Hotkeys, rewind, fast-forward, then the frame(s). Returns false when the frame turned
 * into the load confirmation (already drawn). */
bool run_game_frame(uint64_t down, uint64_t held) {
    const uint64_t live = held & ~g_input_block;
    const uint64_t pressed = down & ~g_input_block;
    g_buttons = live;
    // The settings keep every button to one action, so a hotkey never also presses the NGPC.
    if (g_set.keys[ActLoad] && (pressed & g_set.keys[ActLoad])) {
        open_load_confirm(g_set.slot, Screen::Game);
        if (g_screen == Screen::Confirm) { draw_confirm(); return false; }
    }
    if (g_set.keys[ActSave] && (pressed & g_set.keys[ActSave])) save_state(g_set.slot);
    static bool fast_latched = false;
    if (!g_set.fast_toggle) fast_latched = false;
    else if (g_set.keys[ActFast] && (pressed & g_set.keys[ActFast])) fast_latched = !fast_latched;
    const bool fast_wanted = g_set.fast_toggle ? fast_latched : (live & g_set.keys[ActFast]) != 0;
    const bool rewind_wanted = g_set.rewind && (live & g_set.keys[ActRewind]) != 0;
    static bool told_link = false;
    if ((fast_wanted || rewind_wanted) && g_link_connected) {
        if (!told_link) toast(T("Coupé pendant une partie au câble link", "Not while the link cable is connected"));
        told_link = true;
        fast_latched = false;
    } else if (!fast_wanted && !rewind_wanted) {
        told_link = false;
    }
    g_rewinding = rewind_wanted && !g_link_connected;
    g_fast = fast_wanted && !g_link_connected && !g_rewinding;

    static double total_ms = 0, worst_ms = 0;
    static unsigned n = 0;
    const auto frames_before = g_game.frames;
    const Uint64 t0 = SDL_GetPerformanceCounter();
    if (g_rewinding) {
        /* Each step restores a state two frames older and runs one frame of it, silent
         * and with no input, so the picture follows: back at twice real speed. */
        if (rewind_step()) {
            g_buttons = 0;
            g_mute = true;
            retro_run();
            g_mute = false;
        }
    } else {
        const int runs = g_fast ? g_set.fast_speed : 1;
        for (int i = 0; i < runs; ++i) {
            g_mute = i > 0;                    // fast-forward: one frame of sound in N
            retro_run();
            rewind_capture();
            ++g_game.frames;
        }
        g_mute = false;
    }
    /* Emulation cost per frame, logged every 10 s at normal speed: under 16.6 ms the
     * Switch keeps 60 fps; the number to read first if a game stutters. */
    if (!g_fast && !g_rewinding) {
        const double ms = (SDL_GetPerformanceCounter() - t0) * 1000.0 / SDL_GetPerformanceFrequency();
        total_ms += ms;
        worst_ms = std::max(worst_ms, ms);
        if (++n == 600) {
            log_line("emulation: %.2f ms/frame average, %.2f worst\n", total_ms / n, worst_ms);
            total_ms = worst_ms = 0;
            n = 0;
        }
    }
    if (frames_before / 120 != g_game.frames / 120) flush_save(true);
    return true;
}

/* The game, plus a small rewind / fast-forward badge in its top-left corner. */
void draw_game_overlay() {
    draw_game();
    if (!g_rewinding && !g_fast) return;
    const SDL_Rect r = game_rect();
    const int bx = std::max(8, r.x + 12), by = r.y + 12;
    fill_round(bx, by, g_fast ? 128 : 76, 40, 10, kBgMenu, 210);
    const float cy = static_cast<float>(by + 20), x0 = static_cast<float>(bx + 14);
    if (g_rewinding) {
        polygon_fan({{x0 + 22, cy - 11}, {x0 + 22, cy + 11}, {x0, cy}}, SDL_FPoint{x0 + 15, cy}, kAccent);
        polygon_fan({{x0 + 46, cy - 11}, {x0 + 46, cy + 11}, {x0 + 24, cy}}, SDL_FPoint{x0 + 39, cy}, kAccent);
    } else {
        polygon_fan({{x0, cy - 11}, {x0 + 22, cy}, {x0, cy + 11}}, SDL_FPoint{x0 + 7, cy}, kAccent);
        polygon_fan({{x0 + 24, cy - 11}, {x0 + 46, cy}, {x0 + 24, cy + 11}}, SDL_FPoint{x0 + 31, cy}, kAccent);
        draw_text(g_font_small, g_sym.times + std::to_string(g_set.fast_speed), bx + 70, by + 8, kText);
    }
}

// ---------------------------------------------------------------- applet / startup --
AppletHookCookie g_hook_cookie;
void applet_hook(AppletHookType hook, void*) {
    // Leaving for the HOME menu: the system may close us from there without asking.
    if (hook == AppletHookType_OnFocusState && appletGetFocusState() != AppletFocusState_InFocus) {
        flush_save();
        save_resume();
        bank_playtime();
    }
}

void make_dirs() {
#ifdef __SWITCH__
    mkdir("sdmc:/switch", 0777);
#endif
    mkdir(kBaseDir, 0777);
    mkdir(kRomDir, 0777);
    mkdir(kSaveDir, 0777);
    mkdir(kStateDir, 0777);
    mkdir(kThumbDir, 0777);
    mkdir(kCoverDir, 0777);
}

void detect_language() {
    if (R_FAILED(setInitialize())) return;
    u64 code = 0;
    SetLanguage lang = SetLanguage_ENUS;
    if (R_SUCCEEDED(setGetSystemLanguage(&code)) && R_SUCCEEDED(setMakeLanguage(code, &lang))) {
        switch (lang) {
        case SetLanguage_FR: case SetLanguage_FRCA: g_system_lang = LangFr; break;
        case SetLanguage_JA: g_system_lang = LangJa; break;
        case SetLanguage_PT: case SetLanguage_PTBR: g_system_lang = LangPt; break;   // the PC's pt_PT
        case SetLanguage_ZHCN: case SetLanguage_ZHHANS: g_system_lang = LangZhHans; break;
        case SetLanguage_ZHTW: case SetLanguage_ZHHANT: g_system_lang = LangZhHant; break;
        default: g_system_lang = LangEn; break;
        }
    }
    setExit();
}

void close_fonts() {
    clear_text_cache();
    for (auto& kv : g_chain)
        for (TTF_Font* f : kv.second) TTF_CloseFont(f);
    g_chain.clear();
    g_font_small = g_font_card = g_font = g_font_title = nullptr;
}

bool open_fonts() {
    static bool ready = false;
    if (!ready) {
        if (TTF_Init() != 0) return false;
        if (R_FAILED(plInitialize(PlServiceType_User))) return false;
        ready = true;
    }
    std::vector<int> order;
    if (g_lang == LangZhHans)
        order = {PlSharedFontType_ChineseSimplified, PlSharedFontType_ExtChineseSimplified,
                 PlSharedFontType_Standard, PlSharedFontType_ChineseTraditional};
    else if (g_lang == LangZhHant)
        order = {PlSharedFontType_ChineseTraditional, PlSharedFontType_Standard,
                 PlSharedFontType_ChineseSimplified, PlSharedFontType_ExtChineseSimplified};
    else
        order = {PlSharedFontType_Standard, PlSharedFontType_ChineseSimplified,
                 PlSharedFontType_ExtChineseSimplified, PlSharedFontType_ChineseTraditional};
    std::vector<PlFontData> data;
    for (int type : order) {
        PlFontData font{};
        if (R_SUCCEEDED(plGetSharedFontByType(&font, static_cast<PlSharedFontType>(type))) && font.address)
            data.push_back(font);
    }
    if (data.empty()) return false;
    auto open = [&](int size) -> TTF_Font* {
        std::vector<TTF_Font*> chain;
        for (const PlFontData& d : data)
            if (TTF_Font* f = TTF_OpenFontRW(SDL_RWFromConstMem(d.address, d.size), 1, size)) chain.push_back(f);
        if (chain.empty()) return nullptr;
        g_chain[chain[0]] = chain;
        return chain[0];
    };
    g_font_small = open(19);
    g_font_card = open(21);
    g_font = open(25);
    g_font_title = open(34);
    check_symbols(g_font);
    return g_font_small && g_font_card && g_font && g_font_title;
}

/* The settings' choice, or the Switch's language; new fonts if the chain changes. */
void apply_language() {
    g_lang = g_set.ui_lang >= 0 ? g_set.ui_lang : g_system_lang;
    log_line("interface language: %s\n", kLangCodes[g_lang]);
    close_fonts();
    if (!open_fonts()) log_line("fonts unavailable: %s\n", SDL_GetError());
}

} // namespace

int main(int, char**) {
    make_dirs();
    std::remove(kPrevLog);                 // keep the last run's log: after a crash, it is the one to read
    std::rename(kLogFile, kPrevLog);
    g_log = std::fopen(kLogFile, "w");
    std::set_terminate(on_terminate);
    log_line("NgpCraft Switch %s\n", kVersion);
    detect_language();
    load_languages();
    load_settings();
    g_lang = g_set.ui_lang >= 0 ? g_set.ui_lang : g_system_lang;
    load_library();
    find_bios();

#ifdef __SWITCH__
    // BSD sockets, for the link cable (libretro/cable_link.hpp). Harmless when unplugged.
    const bool sockets = R_SUCCEEDED(socketInitializeDefault());
    if (!sockets) log_line("sockets unavailable: no link cable\n");
#endif
    if (g_set.link != LinkOff) save_link_config();
    padConfigureInput(1, HidNpadStyleSet_NpadStandard);
    PadState pad;
    padInitializeDefault(&pad);

    if (SDL_Init(SDL_INIT_VIDEO | SDL_INIT_AUDIO) != 0) {
        log_line("SDL_Init: %s\n", SDL_GetError());
        return 1;
    }
    IMG_Init(IMG_INIT_PNG | IMG_INIT_JPG | IMG_INIT_WEBP);
    SDL_Window* window = SDL_CreateWindow("NgpCraft", SDL_WINDOWPOS_CENTERED, SDL_WINDOWPOS_CENTERED,
                                          kScreenW, kScreenH, 0);
    g_renderer = SDL_CreateRenderer(window, -1, SDL_RENDERER_ACCELERATED | SDL_RENDERER_PRESENTVSYNC);
    SDL_SetHint(SDL_HINT_RENDER_SCALE_QUALITY, "0");          // nearest: crisp pixels
    /* Everything is drawn in 1280x720 coordinates. If the system hands the window a
     * 1080p framebuffer when docked, SDL scales the whole picture instead of the UI
     * landing in the top-left corner. */
    SDL_RenderSetLogicalSize(g_renderer, kScreenW, kScreenH);
    g_game_tex = SDL_CreateTexture(g_renderer, SDL_PIXELFORMAT_RGB888,
                                   SDL_TEXTUREACCESS_STREAMING, kGameW, kGameH);
    if (!open_fonts()) log_line("fonts unavailable: %s\n", SDL_GetError());

    SDL_AudioSpec want{}, have{};
    want.freq = kSampleRate;
    want.format = AUDIO_S16SYS;
    want.channels = 2;
    want.samples = 1024;
    g_audio = SDL_OpenAudioDevice(nullptr, 0, &want, &have, 0);
    if (!g_audio) log_line("audio unavailable: %s\n", SDL_GetError());
    else log_line("audio: %d Hz, %d ch\n", have.freq, have.channels);

    appletHook(&g_hook_cookie, applet_hook, nullptr);

    retro_set_environment(environment);
    retro_set_video_refresh(video_refresh);
    retro_set_audio_sample(audio_sample);
    retro_set_audio_sample_batch(audio_batch);
    retro_set_input_poll(input_poll);
    retro_set_input_state(input_state);
    retro_init();

    rescan();
    log_memory("at start-up");
    bool running = true;
    int errors = 0;
    while (running && appletMainLoop()) {
      /* An error in one frame (memory, mostly) closes the game, saved, and goes back to the
       * library: the player gets a message and the log a reason, not a fatal screen. */
      try {
        SDL_Event ev;
        while (SDL_PollEvent(&ev))
            if (ev.type == SDL_QUIT) running = false;

        padUpdate(&pad);
        const uint64_t held = padGetButtons(&pad);
        const uint64_t down = padGetButtonsDown(&pad);

        SDL_SetRenderDrawColor(g_renderer, 0, 0, 0, 255);
        SDL_RenderClear(g_renderer);

        switch (g_screen) {
        case Screen::Shell:
            collect_thumbnails();
            running = update_shell(down, held);
            if (g_screen == Screen::Shell) draw_shell();
            else draw_game();
            break;
        case Screen::Game:
            if (down & HidNpadButton_Minus) {
                open_menu();
                draw_menu();
                break;
            }
            g_input_block &= held;                 // a released button is free again
            if (run_game_frame(down, held)) draw_game_overlay();
            break;
        case Screen::Confirm:
            update_confirm(down, held);
            if (g_screen == Screen::Confirm) draw_confirm();
            else if (g_screen == Screen::Menu) draw_menu();
            else draw_game();
            break;
        case Screen::Menu:
            update_menu(down, held);
            if (g_screen == Screen::Menu) draw_menu();
            else if (g_screen == Screen::Game) draw_game();
            else draw_shell();
            break;
        }
        draw_toast();
        SDL_RenderPresent(g_renderer);
      } catch (...) {
        log_current_exception("the main loop");
        if (++errors > 3) break;
        SDL_RenderSetClipRect(g_renderer, nullptr);
        rewind_release_memory();
        clear_text_cache();
        g_cap.active = g_fb.active = false;
        try { stop_game(); } catch (...) { log_current_exception("leaving the game"); g_game.running = false; }
        g_screen = Screen::Shell;
        toast(T("Erreur : partie fermée et sauvegardée (voir ngpcraft.log)",
                "Error: game closed and saved (see ngpcraft.log)"));
      }
    }

    stop_thumbnails();
    stop_game();
    retro_deinit();
    appletUnhook(&g_hook_cookie);
    clear_covers();
    close_fonts();
    TTF_Quit();
    plExit();
    IMG_Quit();
#ifdef __SWITCH__
    if (sockets) socketExit();
#endif
    if (g_audio) SDL_CloseAudioDevice(g_audio);
    g_audio = 0;
    SDL_DestroyTexture(g_game_tex);
    if (g_filter_tex) SDL_DestroyTexture(g_filter_tex);
    SDL_DestroyRenderer(g_renderer);
    SDL_DestroyWindow(window);
    SDL_Quit();
    log_line("bye\n");
    if (g_log) std::fclose(g_log);
    return 0;
}

#ifdef __SWITCH__
/* libnx calls this on EVERY way out, abort() included. The homebrew launcher unmaps our code
 * right after: a thread still alive then dies on its next instruction, and the console shows
 * a fatal 2168-0001 blaming the innocent sound thread (report of 2026-12-24) instead of
 * going back to the launcher. On a normal exit both are already stopped. */
extern "C" void userAppExit(void) {
    if (g_thumbs.started && threadGetSelf() != &g_thumbs.thread) stop_thumbnails();
    if (g_audio) {
        log_line("stopped by an error: closing the sound\n");
        SDL_CloseAudioDevice(g_audio);
        g_audio = 0;
    }
}
#endif
