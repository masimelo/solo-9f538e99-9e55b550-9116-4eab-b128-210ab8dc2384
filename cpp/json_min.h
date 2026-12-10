// Minimal self-contained JSON parser/serializer for the mirror solver library.
// C++17, no external dependencies.
#ifndef MIRROR_JSON_MIN_H
#define MIRROR_JSON_MIN_H

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <utility>
#include <vector>

namespace mj {

struct Value {
    enum Type { Null, Bool, Num, Str, Arr, Obj } type = Null;
    bool b = false;
    double num = 0.0;
    std::string str;
    std::vector<Value> arr;
    std::vector<std::pair<std::string, Value>> obj;

    bool is(const std::string &k) const { return find(k) != nullptr; }
    const Value *find(const std::string &k) const {
        if (type != Obj) return nullptr;
        for (const auto &kv : obj) if (kv.first == k) return &kv.second;
        return nullptr;
    }
    Value *find_mut(const std::string &k) {
        if (type != Obj) return nullptr;
        for (auto &kv : obj) if (kv.first == k) return &kv.second;
        return nullptr;
    }
    double as_num(double def = 0.0) const {
        if (type == Num) return num;
        if (type == Bool) return b ? 1.0 : 0.0;
        return def;
    }
    bool as_bool(bool def = false) const {
        if (type == Bool) return b;
        if (type == Num) return num != 0.0;
        return def;
    }
    const std::string &as_str() const { static std::string empty; return type == Str ? str : empty; }

    static Value make_num(double x) { Value v; v.type = Num; v.num = x; return v; }
    static Value make_bool(bool x) { Value v; v.type = Bool; v.b = x; return v; }
    static Value make_null() { Value v; v.type = Null; return v; }
    static Value make_str(const std::string &x) { Value v; v.type = Str; v.str = x; return v; }
    static Value make_arr() { Value v; v.type = Arr; return v; }
    static Value make_obj() { Value v; v.type = Obj; return v; }

    void set(const std::string &k, Value v) {
        if (type != Obj) { type = Obj; obj.clear(); }
        for (auto &kv : obj) {
            if (kv.first == k) { kv.second = std::move(v); return; }
        }
        obj.emplace_back(k, std::move(v));
    }
    void push(Value v) { type = Arr; arr.push_back(std::move(v)); }

    std::string dump() const {
        std::string out;
        dump_into(out, 0);
        return out;
    }

    static std::string escape(const std::string &s) {
        std::string o;
        o.reserve(s.size() + 8);
        for (unsigned char c : s) {
            switch (c) {
                case '"': o += "\\\""; break;
                case '\\': o += "\\\\"; break;
                case '\b': o += "\\b"; break;
                case '\f': o += "\\f"; break;
                case '\n': o += "\\n"; break;
                case '\r': o += "\\r"; break;
                case '\t': o += "\\t"; break;
                default:
                    if (c < 0x20) {
                        char buf[8];
                        std::snprintf(buf, sizeof(buf), "\\u%04x", c);
                        o += buf;
                    } else o.push_back((char)c);
            }
        }
        return o;
    }

    static std::string fmt_num(double x) {
        if (!std::isfinite(x)) return "null";
        char buf[32];
        // 12 significant digits: far below the 1e-3-ish tolerances, keeps output compact.
        int n = std::snprintf(buf, sizeof(buf), "%.12g", x);
        (void)n;
        std::string s(buf);
        if (s.find('.') == std::string::npos &&
            s.find('e') == std::string::npos &&
            s.find('E') == std::string::npos) {
            // keep integer-looking values valid JSON (they already are); nothing to do
        }
        return s;
    }

private:
    void dump_into(std::string &out, int depth) const {
        switch (type) {
            case Null: out += "null"; break;
            case Bool: out += b ? "true" : "false"; break;
            case Num: out += fmt_num(num); break;
            case Str: out += '"'; out += escape(str); out += '"'; break;
            case Arr: {
                out.push_back('[');
                for (size_t i = 0; i < arr.size(); ++i) {
                    if (i) out.push_back(',');
                    arr[i].dump_into(out, depth + 1);
                }
                out.push_back(']');
                break;
            }
            case Obj: {
                out.push_back('{');
                for (size_t i = 0; i < obj.size(); ++i) {
                    if (i) out.push_back(',');
                    out += '"'; out += escape(obj[i].first); out += "\":";
                    obj[i].second.dump_into(out, depth + 1);
                }
                out.push_back('}');
                break;
            }
        }
    }
};

class Parser {
public:
    static bool parse(const std::string &text, Value &out, std::string &err) {
        Parser p(text);
        p.skip_ws();
        if (!p.parse_value(out)) { err = p.err; return false; }
        p.skip_ws();
        if (p.pos < p.s.size()) { err = "trailing characters at offset " + std::to_string(p.pos); return false; }
        return true;
    }

private:
    const std::string &s;
    size_t pos = 0;
    std::string err;

    explicit Parser(const std::string &text) : s(text) {}

    void set_err(const std::string &m) { if (err.empty()) err = m + " at offset " + std::to_string(pos); }

    void skip_ws() {
        while (pos < s.size()) {
            char c = s[pos];
            if (c == ' ' || c == '\t' || c == '\n' || c == '\r') ++pos;
            else break;
        }
    }

    bool peek(char c) { skip_ws(); return pos < s.size() && s[pos] == c; }

    bool parse_value(Value &v) {
        skip_ws();
        if (pos >= s.size()) { set_err("unexpected end of JSON"); return false; }
        char c = s[pos];
        if (c == '{') return parse_obj(v);
        if (c == '[') return parse_arr(v);
        if (c == '"') { std::string t; if (!parse_str(t)) return false; v.type = Value::Str; v.str = t; return true; }
        if (c == 't' || c == 'f') return parse_bool(v);
        if (c == 'n') return parse_null(v);
        return parse_num(v);
    }

    bool parse_obj(Value &v) {
        v = Value::make_obj();
        ++pos; // {
        skip_ws();
        if (pos < s.size() && s[pos] == '}') { ++pos; return true; }
        while (true) {
            skip_ws();
            if (pos >= s.size() || s[pos] != '"') { set_err("expected object key string"); return false; }
            std::string key;
            if (!parse_str(key)) return false;
            skip_ws();
            if (pos >= s.size() || s[pos] != ':') { set_err("expected ':'"); return false; }
            ++pos;
            Value val;
            if (!parse_value(val)) return false;
            v.obj.emplace_back(std::move(key), std::move(val));
            skip_ws();
            if (pos >= s.size()) { set_err("unterminated object"); return false; }
            if (s[pos] == ',') { ++pos; continue; }
            if (s[pos] == '}') { ++pos; return true; }
            set_err("expected ',' or '}'");
            return false;
        }
    }

    bool parse_arr(Value &v) {
        v = Value::make_arr();
        ++pos; // [
        skip_ws();
        if (pos < s.size() && s[pos] == ']') { ++pos; return true; }
        while (true) {
            Value val;
            if (!parse_value(val)) return false;
            v.arr.push_back(std::move(val));
            skip_ws();
            if (pos >= s.size()) { set_err("unterminated array"); return false; }
            if (s[pos] == ',') { ++pos; continue; }
            if (s[pos] == ']') { ++pos; return true; }
            set_err("expected ',' or ']'");
            return false;
        }
    }

    bool parse_str(std::string &out) {
        ++pos; // opening quote
        while (pos < s.size()) {
            char c = s[pos++];
            if (c == '"') return true;
            if (c == '\\') {
                if (pos >= s.size()) { set_err("bad escape"); return false; }
                char e = s[pos++];
                switch (e) {
                    case '"': out.push_back('"'); break;
                    case '\\': out.push_back('\\'); break;
                    case '/': out.push_back('/'); break;
                    case 'b': out.push_back('\b'); break;
                    case 'f': out.push_back('\f'); break;
                    case 'n': out.push_back('\n'); break;
                    case 'r': out.push_back('\r'); break;
                    case 't': out.push_back('\t'); break;
                    case 'u': {
                        if (pos + 4 > s.size()) { set_err("bad \\u escape"); return false; }
                        unsigned code = 0;
                        for (int k = 0; k < 4; ++k) {
                            char h = s[pos++];
                            code <<= 4;
                            if (h >= '0' && h <= '9') code |= (unsigned)(h - '0');
                            else if (h >= 'a' && h <= 'f') code |= (unsigned)(h - 'a' + 10);
                            else if (h >= 'A' && h <= 'F') code |= (unsigned)(h - 'A' + 10);
                            else { set_err("bad hex digit in \\u"); return false; }
                        }
                        if (code < 0x80) out.push_back((char)code);
                        else {
                            // Encode as UTF-8 (BMP only, sufficient for our inputs).
                            if (code < 0x800) {
                                out.push_back((char)(0xC0 | (code >> 6)));
                                out.push_back((char)(0x80 | (code & 0x3F)));
                            } else {
                                out.push_back((char)(0xE0 | (code >> 12)));
                                out.push_back((char)(0x80 | ((code >> 6) & 0x3F)));
                                out.push_back((char)(0x80 | (code & 0x3F)));
                            }
                        }
                        break;
                    }
                    default: set_err("unknown escape"); return false;
                }
            } else {
                out.push_back(c);
            }
        }
        set_err("unterminated string");
        return false;
    }

    bool parse_bool(Value &v) {
        if (s.compare(pos, 4, "true") == 0) { pos += 4; v.type = Value::Bool; v.b = true; return true; }
        if (s.compare(pos, 5, "false") == 0) { pos += 5; v.type = Value::Bool; v.b = false; return true; }
        set_err("invalid literal");
        return false;
    }

    bool parse_null(Value &v) {
        if (s.compare(pos, 4, "null") == 0) { pos += 4; v.type = Value::Null; return true; }
        set_err("invalid literal");
        return false;
    }

    bool parse_num(Value &v) {
        size_t start = pos;
        if (pos < s.size() && (s[pos] == '-' || s[pos] == '+')) ++pos;
        while (pos < s.size()) {
            char c = s[pos];
            if ((c >= '0' && c <= '9') || c == '.' || c == 'e' || c == 'E' || c == '+' || c == '-') ++pos;
            else break;
        }
        std::string tok = s.substr(start, pos - start);
        if (tok.empty() || tok == "-" || tok == "+" || tok == ".") { set_err("invalid number"); return false; }
        char *end = nullptr;
        double x = std::strtod(tok.c_str(), &end);
        if (end == tok.c_str() || !std::isfinite(x)) { set_err("invalid number: " + tok); return false; }
        v.type = Value::Num; v.num = x;
        return true;
    }
};

} // namespace mj

#endif
