# Embeds switch/lang/*.json into a header read at start-up: one { code, text } pair per
# file, code = the file name (ja, pt_PT, zh_CN, zh_TW). Run with -DLANG_DIR= -DOUTPUT=.
file(GLOB files "${LANG_DIR}/*.json")
list(SORT files)
set(out "// Generated from switch/lang/*.json by switch/cmake/embed_lang.cmake. Do not edit.\n")
string(APPEND out "#pragma once\nstruct LangFile { const char* code; const char* json; };\n")
string(APPEND out "static const LangFile kLangFiles[] = {\n")
foreach(f IN LISTS files)
    get_filename_component(code "${f}" NAME_WE)
    file(READ "${f}" text)
    string(APPEND out "    {\"${code}\", R\"NGPCLANG(${text})NGPCLANG\"},\n")
endforeach()
string(APPEND out "    {nullptr, nullptr}};\n")
file(WRITE "${OUTPUT}" "${out}")
