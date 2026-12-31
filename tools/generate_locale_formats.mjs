// Generates engine/intl_cldr_{dates,numbers,zones}.blood from the CLDR 48.2 JSON packages.
// generate_locale_data.mjs runs this too. The daylight flags come from the running ICU.
// ICU 78.3 uses this revision. Pass a directory with NAME.tgz archives and root.xml to work offline.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const VERSION = "48.2.0";
const ARCHIVES = {
  "cldr-bcp47": "b4a4f36a891b9fde1ffeddf1b1cb7f87d025656a58415291a96b563a82700fe0",
  "cldr-core": "5310e0c7a06c1feb83dc8e54c8584bbe0b9c2ea8320172a18d541986b124585d",
  "cldr-dates-full": "0256f1cefeca14f7d515be4872dda48fcdd7e75381430f25aafd0143eae5b430",
  "cldr-numbers-full": "2d17a1453c559a62112caeed52e0bcfe3cb8539c99d239ae7b7ed4d0827679d9",
  "cldr-units-full": "754d55f183570c53029a77493302f432fb3e905df35a715f9cb022e2ebcb093c",
  "cldr-cal-buddhist-full": "3429cb832bef99a978863f11a6afd8b36f5ce981ab18c51481648cef479400ff",
  "cldr-cal-chinese-full": "cf6acfa7725a6cbd4fe9504169d2d978a204731730db8b367dacff89e77fcbf2",
  "cldr-cal-coptic-full": "abc83085e46f6d3ee1b39f886f2c81da0f6a7aec11f6988f1644f7638c22ea5c",
  "cldr-cal-dangi-full": "67171aaa6fe075c0ba3c86c67788a26c8b6f5f595d5fb76276a0fbaddc722e73",
  "cldr-cal-ethiopic-full": "0c31d3c862f91bc7495a757e6e845fa0077b29f942d7e19d6715ce694c3a3126",
  "cldr-cal-hebrew-full": "b06b8f2834564e843a3bda0410b9cc6152b010a54e08fda34d3530892a0d3e7f",
  "cldr-cal-indian-full": "13dce446625868d858199117d88cbeee3e15fb520994dbf33f94dbf28cb3ea03",
  "cldr-cal-islamic-full": "ea139d42f68105a135d72e49eed1eb84d6e6970173b35e83924412c12022b885",
  "cldr-cal-japanese-full": "05d2e6709e87349ee8dfbe733b93b2e8a8da375164d838b9aa01fc5d759ec49b",
  "cldr-cal-persian-full": "937af05a2e84a3a38e9fd6880888c622ff14db6577fc254d71a91d2e0442f41f",
  "cldr-cal-roc-full": "c90f6e4b718d1384f11a1b005101f26e6b6573e08274584ce84a51f3e4530983",
};
// The JSON packages lack the ISO 8601 patterns, which only root and zh define.
const ROOT_XML = "f69ab139130793ab721b6d1be8c1385b9a051e0b7c5893615533bcfa7bab0448";
const ISO_ZH = {"MMMEd.M": "MMMd日 E\u2009–\u2009MMMd日 E", "yMEd.M": "y-MM-dd E\u2009–\u2009y-MM-dd E", "yMEd.d": "y-MM-dd E\u2009–\u2009y-MM-dd E",
  "yMEd.y": "y-MM-dd E\u2009–\u2009y-MM-dd E", "yMMM.M": "y年MMM–MMM", "yMMM.y": "y年MMM\u2009–\u2009y年MMM", "yMMMEd.M": "y年MMMd日 E\u2009–\u2009MMMd日 E",
  "yMMMEd.d": "y年MMMd日 E\u2009–\u2009MMMd日 E", "yMMMEd.y": "y年MMMd日 E\u2009–\u2009y年MMMd日 E", "yMMMM.M": "y年MMM–MMM", "yMMMM.y": "y年MMMM\u2009–\u2009y年MMMM",
  "yMMMd.M": "y年MMMd日\u2009–\u2009MMMd日", "yMMMd.d": "y年MMMd–d日", "yMMMd.y": "y年MMMd日\u2009–\u2009y年MMMd日"};
// Symbols by position, from the same revision's main/*.xml.
const SPACED = {1: "\u00a0", 4: "\u061c−"}, SPACED_EXT = {0: ",", 1: "\u00a0", 4: "\u200e−\u200e"};
const EXTRA_SYMBOLS = {
  fa: {arab: {2: "٪", 6: "E"}}, fr: {arab: {3: "\u200f+"}}, ko: {arab: {3: "\u200f+", 4: "\u200f-"}}, ms: {arabext: {0: "."}},
  nb: {arab: SPACED, arabext: SPACED_EXT}, nn: {arab: SPACED, arabext: SPACED_EXT}, no: {arab: SPACED, arabext: SPACED_EXT},
  sv: {arab: {...SPACED, 6: "×۱۰^"}, arabext: SPACED_EXT}, "zh-Hant": {arab: {4: "-"}, arabext: {3: "+\u200e"}},
};
const NO_NAN = {arab: {8: "NaN"}, arabext: {8: "NaN"}};
Object.assign(EXTRA_SYMBOLS, {fi: NO_NAN, lv: NO_NAN, my: NO_NAN, ru: NO_NAN});
// Percent, currency and accounting patterns for Arabic digits, likewise.
const NORSE = ["#,##0\u00a0%", "¤\u00a0#,##0.00", "¤\u00a0#,##0.00"];
const ARAB_PATTERNS = {fa: ["#,##0%", "\u200e¤#,##0.00", "\u200e¤#,##0.00"], nl: ["#,##0\u00a0%", "#,##0.00\u00a0¤", "#,##0.00\u00a0¤"],
  zh: ["#,##0%"], nb: NORSE, nn: NORSE, no: NORSE};
const LANGS = new Set(("ar be bg bn ca cs da de el en es et fa fi fr gu he hi hr hu id it ja kn ko lt lv ml mr ms my nb nl nn no " +
  "pl pt ro ru sk sl sr sv ta te th tr uk vi zh").split(" "));

const root = mkdtempSync(join(tmpdir(), "cldr-"));
const json = (pkg, name) => JSON.parse(readFileSync(join(root, pkg, "package", name + ".json"), "utf8"));
const exists = (pkg, name) => existsSync(join(root, pkg, "package", name + ".json"));
const text = value => typeof value === "string" ? value : value?._value;

const verified = (data, digest, name) => {
  if (createHash("sha256").update(data).digest("hex") !== digest) throw Error("Unexpected archive " + name);
  return data;
};
const load = async (file, url) => file ? readFileSync(file) : Buffer.from(await (await fetch(url)).arrayBuffer());

async function unpack(offline) {
  for (const [name, digest] of Object.entries(ARCHIVES)) {
    const url = `https://registry.npmjs.org/${name}/-/${name}-${VERSION}.tgz`;
    const data = verified(await load(offline && join(offline, name + ".tgz"), url), digest, name);
    mkdirSync(join(root, name));
    execFileSync("tar", ["-xzf", "-", "-C", join(root, name)], {input: data});
  }
  const url = "https://raw.githubusercontent.com/unicode-org/cldr/release-48-2/common/main/root.xml";
  isoPatterns(verified(await load(offline && join(offline, "root.xml"), url), ROOT_XML, "root.xml").toString());
}

const iso = {};
function isoPatterns(xml) {
  const part = xml.split('<calendar type="iso8601">')[1].split("</calendar>")[0];
  for (const [, id, value] of part.matchAll(/<dateFormatItem id="(\w+)">(.*?)</g)) if (usable(id)) iso["iso8601.s." + id] = value;
  iso["iso8601.fb"] = /<intervalFormatFallback>(.*?)</.exec(part)[1];
  for (const [, id, items] of part.matchAll(/<intervalFormatItem id="(\w+)">(.*?)<\/intervalFormatItem>/gs)) {
    for (const [, field, value] of items.matchAll(/id="(\w)">(.*?)</g)) iso[`iso8601.i.${id}.${field}`] = value;
  }
  for (const [, kind, style, value] of part.matchAll(/<(date|time)FormatLength type="(\w+)">\s*<\w+>\s*<pattern>(.*?)</g)) iso[`iso8601.${kind[0]}.${style}`] = value;
  for (const [, field, value] of part.matchAll(/<appendItem request="([\w-]+)">(.*?)</g)) if (!/^(Quarter|Week)$/.test(field)) iso["iso8601.a." + field] = value;
}

const quote = value => '"' + value.replace(/[\\"]/g, "\\$&").replaceAll("$", "$$$$")
  .replace(/[\p{Cc}\p{Cf}\p{Zs}\p{Zl}\p{Zp}]/gu, c => c === " " ? c : c === "\t" ? "\\t" : `\\u{${c.codePointAt(0).toString(16)}}`) + '"';
const table = entries => "|" + Object.entries(entries).map(([k, v]) => k + "=" + v).join("|") + "|";
function check(key, value) {
  if (/[|\t\n]/.test(value)) throw Error("Separator in " + key + ": " + value);
  return value;
}
// Join list positions and drop empty tails. Lookup treats a missing position as empty.
const join_ = values => values.map(v => check("list", v ?? "")).join("\t").replace(/\t+$/, "");
const HEADER = `namespace bloodjs

// Generated by tools/generate_locale_formats.mjs from Unicode CLDR ${VERSION}.
// Copyright © 2004-2025 Unicode, Inc. Unicode-3.0, see licenses/cldr.txt.
`;

// Every locale stores only what its parent chain (and calendar aliases) does not supply.
let parents, locales, order;
const parent = tag => {
  if (tag === "und") return null;
  if (parents[tag]) return parents[tag] === "root" ? "und" : parents[tag];
  const i = tag.lastIndexOf("-");
  return i < 0 ? "und" : tag.slice(0, i);
};

const CALENDARS = {gregory: ["dates", "gregorian"], generic: ["dates", "generic"], buddhist: ["cal-buddhist"], chinese: ["cal-chinese"],
  coptic: ["cal-coptic"], dangi: ["cal-dangi"], ethiopic: ["cal-ethiopic"], ethioaa: ["cal-ethiopic", "ethiopic-amete-alem"],
  hebrew: ["cal-hebrew"], indian: ["cal-indian"], islamic: ["cal-islamic"], "islamic-civil": ["cal-islamic"],
  "islamic-tbla": ["cal-islamic"], "islamic-umalqura": ["cal-islamic"], japanese: ["cal-japanese"], persian: ["cal-persian"], roc: ["cal-roc"]};
const alias = ca => ca === "gregory" || ca === "generic" ? null : ca.startsWith("islamic-") ? "islamic" :
  ca === "dangi" ? "chinese" : ca === "ethioaa" ? "ethiopic" : "generic";
const PERIODS = ["am", "pm", "noon", "morning1", "morning2", "afternoon1", "afternoon2", "evening1", "evening2", "night1", "night2"];
const DAYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const STYLES = ["full", "long", "medium", "short"];
// Quarters, weeks and other fields that Intl cannot request are left out.
const usable = skeleton => !skeleton.includes("-") && !/[QWwDFcCeu]/.test(skeleton);

function dates(tag) {
  const out = {...iso};
  if (/^zh(?!-Hant)/.test(tag)) for (const k in ISO_ZH) out["iso8601.i." + k] = ISO_ZH[k];
  for (const [ca, [pkg, name = ca]] of Object.entries(CALENDARS)) {
    const data = json("cldr-" + pkg + "-full", `main/${tag}/ca-${name}`).main[tag].dates.calendars[name];
    const put = (key, value) => { out[ca + "." + key] = value; };
    for (const [k, v] of Object.entries(data.dateTimeFormats.availableFormats)) if (usable(k)) put("s." + k, text(v));
    for (const [k, v] of Object.entries(data.dateTimeFormats.intervalFormats)) {
      if (typeof v === "string") put("fb", v);
      else if (usable(k)) for (const [f, x] of Object.entries(v)) if (f.length === 1) put("i." + k + "." + f, x);
    }
    for (const style of STYLES) {
      put("d." + style, text(data.dateFormats[style]));
      put("t." + style, text(data.timeFormats[style]));
      const numbers = data.dateFormats[style]?._numbers;
      if (numbers) put("nu." + style, numbers);
      if (ca === "gregory") put("at." + style, text(data["dateTimeFormats-atTime"].standard[style]));
    }
    if (ca === "gregory") put("mid", text(data.dateTimeFormats.medium));
    for (const [k, v] of Object.entries(data.dateTimeFormats.appendItems)) if (!/^(Quarter|Week)$/.test(k)) put("a." + k, v);
    for (const [wide, w] of [["wide", "w"], ["abbreviated", "a"], ["narrow", "n"]]) {
      const months = names => join_(Object.keys(names).sort((a, b) => parseInt(a) - parseInt(b) || a.length - b.length).map(k => names[k]));
      put("M" + w, months(data.months.format[wide]));
      put("L" + w, months(data.months["stand-alone"][wide]));
      if (ca === "gregory") {
        put("E" + w, join_(DAYS.map(d => data.days.format[wide][d])));
        put("c" + w, join_(DAYS.map(d => data.days["stand-alone"][wide][d])));
        put("B" + w, join_(PERIODS.map(p => data.dayPeriods.format[wide][p])));
      }
      const eras = data.eras?.[{w: "eraNames", a: "eraAbbr", n: "eraNarrow"}[w]] ?? {};
      put("G" + w, join_(Object.keys(eras).filter(k => /^\d+$/.test(k) && (ca !== "japanese" || k > 231))
        .sort((a, b) => a - b).map(k => eras[k])));
    }
    for (const [context, widths] of Object.entries(data.monthPatterns ?? {})) {
      for (const [width, value] of Object.entries(widths)) put(`leap.${context}.${width}`, value.leap);
    }
    if (data.cyclicNameSets?.years) put("U", join_(Object.values(data.cyclicNameSets.years.format.abbreviated)));
  }
  // ICU keeps date and time styles together, so root's times come with root's lunisolar dates.
  const standard = () => json("cldr-cal-chinese-full", "main/und/ca-chinese").main.und.dates.calendars.chinese;
  for (const ca of ["chinese", "dangi"]) {
    if (STYLES.every(s => out[`${ca}.d.${s}`] === text(standard().dateFormats[s]))) {
      for (const s of STYLES) out[`${ca}.t.${s}`] = text(standard().timeFormats[s]);
    }
  }
  const fields = json("cldr-dates-full", `main/${tag}/dateFields`).main[tag].dates.fields;
  for (const k of ["era", "year", "month", "weekday", "day", "dayperiod", "hour", "minute", "second", "zone"]) out["n." + k] = fields[k]?.displayName;
  return out;
}

function resolve(own, tag, key) {
  for (let x = tag; x; x = parent(x)) if (own[x] && key in own[x]) return own[x][key];
  const i = key.indexOf("."), ca = key.slice(0, i), rest = key.slice(i + 1);
  if (!CALENDARS[ca]) return;
  // Stand-alone names repeat the format names unless a locale distinguishes them.
  if (/^[Lc][wan]$/.test(rest)) return resolve(own, tag, ca + "." + (rest[0] === "L" ? "M" : "E") + rest[1]);
  if (/^M[wan]$/.test(rest) && /^(buddhist|japanese|roc)$/.test(ca)) return resolve(own, tag, "gregory." + rest);
  if (ca === "chinese" && /^[si]\./.test(rest)) return;
  if (alias(ca) && !rest.startsWith("nu.")) return resolve(own, tag, alias(ca) + "." + rest);
}

function deltas(read) {
  const own = {};
  const rank = key => {
    const ca = key.split(".")[0];
    return (ca === "gregory" ? 0 : ca === "generic" ? 1 : /^(islamic-|dangi|ethioaa)/.test(ca) ? 3 : 2) * 2 + (/\.[Lc][wan]$/.test(key) ? 1 : 0);
  };
  for (const tag of order) {
    own[tag] = {};
    if (!locales.has(tag)) continue;
    const full = read(tag);
    for (const key of Object.keys(full)) if (full[key] === undefined) delete full[key];
    for (const key of Object.keys(full).sort((a, b) => rank(a) - rank(b) || (a < b ? -1 : 1))) {
      if (resolve(own, tag, key) !== full[key]) own[tag][key] = full[key];
    }
    for (let x = parent(tag); x; x = parent(x)) {
      for (const key in own[x]) if (!(key in full) && resolve(own, tag, key)) own[tag][key] = "";
    }
  }
  return own;
}

// Collect the many skeletons and intervals of one calendar in a single entry.
function group(own) {
  const out = {};
  for (const [key, value] of Object.entries(own)) {
    const match = /^([a-z0-9-]+\.[si])\.(.*)$/.exec(key);
    check(key, match ? value : value.replaceAll("\t", ""));
    if (!match) out[key] = value;
    else out[match[1]] = (out[match[1]] ? out[match[1]] + "\t" : "") + match[2] + ":" + value;
  }
  return out;
}

const UNITS = ("acre bit byte celsius centimeter day degree fahrenheit fluid-ounce foot gallon gigabit gigabyte gram hectare hour " +
  "inch kilobit kilobyte kilogram kilometer liter megabit megabyte meter microsecond mile mile-scandinavian milliliter millimeter " +
  "millisecond minute month nanosecond ounce percent petabyte pound second stone terabit terabyte week yard year").split(" ");
const NAMED = new Set(("AED ARS AUD BDT BGN BRL CAD CHF CLP CNY COP CZK DKK EGP EUR GBP HKD HUF IDR ILS INR JPY KRW MXN MYR NGN NOK NZD " +
  "PHP PKR PLN RON RUB SAR SEK SGD THB TRY TWD UAH USD VND XDR ZAR").split(" "));
const PLURALS = ["zero", "one", "two", "few", "many"];
// "other" first, then only the categories that differ from it.
const plural = pick => {
  const other = pick("other");
  if (["0", "1", "other", ...PLURALS].some(p => pick(p)?.includes("~"))) throw Error("Separator in " + other);
  return [other, ...["0", "1", ...PLURALS].filter(p => pick(p) !== undefined && pick(p) !== other).map(p => p + ":" + pick(p))].join("~");
};
const compact = patterns => {
  const rows = [];
  for (let i = 3; patterns["1" + "0".repeat(i) + "-count-other"]; i++) rows.push(plural(p => patterns["1" + "0".repeat(i) + "-count-" + p]));
  return join_(rows);
};

function numbers(tag) {
  const out = {}, data = json("cldr-numbers-full", `main/${tag}/numbers`).main[tag].numbers;
  out.nu = data.defaultNumberingSystem;
  out.min = data.minimumGroupingDigits;
  for (const key of Object.keys(data)) {
    const nu = /^symbols-numberSystem-(.*)$/.exec(key)?.[1];
    if (!nu) continue;
    const s = data[key], of = name => data[name + "-numberSystem-" + nu];
    out[nu + ".sym"] = join_([s.decimal, s.group, s.percentSign, s.plusSign, s.minusSign, s.approximatelySign, s.exponential,
      s.infinity, s.nan, s.currencyDecimal, s.currencyGroup]);
    const money = of("currencyFormats"), decimal = of("decimalFormats");
    out[nu + ".pat"] = join_([decimal.standard, of("percentFormats").standard, money.standard, money.accounting, of("miscPatterns").range]);
    if (decimal.long) out[nu + ".cl"] = compact(decimal.long.decimalFormat);
    if (decimal.short) out[nu + ".cs"] = compact(decimal.short.decimalFormat);
    if (money.short) {
      out[nu + ".cc"] = compact(money.short.standard);
    }
    if (nu === "latn") out[nu + ".cu"] = plural(p => money["unitPattern-count-" + p]);
  }
  // The JSON packages omit the systems that a locale does not use by default.
  const extra = EXTRA_SYMBOLS[tag.startsWith("zh-Hant") ? "zh-Hant" : tag.split("-")[0]] ?? {}, own = data["symbols-numberSystem-latn"].nan;
  if (!out["arab.sym"]) {
    out["arab.sym"] = join_(Object.assign(["٫", "٬", "٪\u061c", "\u061c+", "\u061c-", "~", "اس", "∞", own], extra.arab));
    out["arab.pat"] = join_(["", ...ARAB_PATTERNS[tag.startsWith("zh-Hant") ? "" : tag.split("-")[0]] ?? ["#,##0%", "#,##0.00\u00a0¤", "#,##0.00\u00a0¤"]]);
  }
  out["arabext.sym"] ??= join_(Object.assign(["٫", "٬", "٪", "\u200e+\u200e", "\u200e-\u200e", "~", "×۱۰^", "∞", own], extra.arabext));
  if (ARAB_PATTERNS[tag] === NORSE) out["other.pat"] = join_(["", "", ...NORSE.slice(1)]);
  if (tag === "my") out["latn.cu"] = "{0} {1}";
  const currencies = json("cldr-numbers-full", `main/${tag}/currencies`).main[tag].numbers.currencies;
  for (const [code, c] of Object.entries(currencies)) {
    const symbol = c.symbol === code ? "" : c.symbol, narrow = c["symbol-alt-narrow"];
    if (symbol || narrow) out["$" + code] = join_([symbol, narrow]);
    if (c.pattern && NAMED.has(code)) out["$p" + code] = c.pattern;
    if (NAMED.has(code)) out["$n" + code] = plural(p => c["displayName-count-" + p] ?? (p === "other" ? c.displayName : undefined));
  }
  const units = json("cldr-units-full", `main/${tag}/units`).main[tag].units;
  for (const [width, w] of [["long", "l"], ["short", "s"], ["narrow", "n"]]) {
    const all = units[width];
    out["per." + w] = all.per.compoundUnitPattern;
    for (const [key, value] of Object.entries(all)) {
      const unit = key.slice(key.indexOf("-") + 1), parts = unit.split("-per-");
      if (!value["unitPattern-count-other"] || !parts.every(p => UNITS.includes(p)) || parts.length > 2) continue;
      out["u" + w + "." + unit] = plural(p => value["unitPattern-count-" + p]);
      if (value.perUnitPattern) out["p" + w + "." + unit] = value.perUnitPattern;
    }
  }
  const fields = json("cldr-dates-full", `main/${tag}/dateFields`).main[tag].dates.fields;
  for (const unit of ["second", "minute", "hour", "day", "week", "month", "quarter", "year"]) {
    for (const [suffix, w] of [["", "l"], ["-short", "s"], ["-narrow", "n"]]) {
      const f = fields[unit + suffix];
      out["r" + w + "." + unit] = join_([...["past", "future"].map(t => plural(p => f["relativeTime-type-" + t]["relativeTimePattern-count-" + p])),
        ...[-2, -1, 0, 1, 2].map(n => f["relative-type-" + n])]);
    }
  }
  return out;
}

function zones(tag) {
  const data = json("cldr-dates-full", `main/${tag}/timeZoneNames`).main[tag].dates.timeZoneNames, out = {};
  out.fmt = join_([data.hourFormat, data.gmtFormat, data.gmtZeroFormat, data.regionFormat, data.fallbackFormat]);
  const names = v => join_(["long", "short"].flatMap(w => ["generic", "standard", "daylight"].map(k => {
    const name = v[w]?.[k];
    return name === "∅∅∅" ? "" : name;
  })));
  for (const [zone, v] of Object.entries(data.metazone ?? {})) if (names(v)) out[zone] = names(v);
  const walk = (path, node) => {
    if (node._type === "zone") {
      if (node.long || node.short) out[path] = names(node);
      if (node.exemplarCity && node.exemplarCity !== "∅∅∅") out["@" + path] = node.exemplarCity;
    } else for (const [k, v] of Object.entries(node)) if (typeof v === "object") walk(path ? path + "/" + k : k, v);
  };
  walk("", data.zone);
  return out;
}

function shared() {
  const supplemental = name => json("cldr-core", "supplemental/" + name).supplemental;
  let out = "";
  const add = (name, entries) => { out += `const ${name}: str = ${quote(table(entries))}\n`; };
  add("CLDR_MIN_DAYS", supplemental("weekData").weekData.minDays);
  add("CLDR_PARENTS", Object.fromEntries(order.filter(t => parents[t] && t !== "und").map(t => [t, parent(t)])));
  const rules = {}, known = l => LANGS.has(l.split("-")[0]);
  for (const [file, kind] of [["plurals", "cardinal"], ["ordinals", "ordinal"]]) {
    for (const [lang, set] of Object.entries(supplemental(file)["plurals-type-" + kind])) {
      if (lang === "root") continue;
      rules[kind[0] + "." + lang] = join_(["many", "zero", "one", "two", "few"].filter(p => set["pluralRule-count-" + p])
        .map(p => p + ":" + set["pluralRule-count-" + p].split("@")[0].trim()));
    }
  }
  for (const [lang, set] of Object.entries(supplemental("pluralRanges").plurals)) {
    rules["r." + lang] = join_(Object.entries(set).map(([k, v]) => {
      const [, a, b] = /^pluralRange-start-(.*)-end-(.*)$/.exec(k);
      return a + "," + b + ":" + v;
    }));
  }
  const hour = value => +value.split(":")[0];
  for (const [lang, set] of Object.entries(supplemental("dayPeriods").dayPeriodRuleSet)) {
    if (known(lang)) rules["b." + lang] = join_(Object.entries(set).filter(([k]) => k !== "midnight")
      .map(([k, v]) => v._at ? PERIODS.indexOf(k) + ":at" : `${PERIODS.indexOf(k)}:${hour(v._from)}-${hour(v._before)}`));
  }
  add("CLDR_RULES", rules);
  const meta = {}, zoneAlias = {}, info = supplemental("metaZones").metaZones;
  const minutes = value => value ? Date.parse(value.replace(" ", "T") + "Z") / 60000 : "";
  const walk = (path, node) => {
    if (Array.isArray(node)) meta[path] = join_(node.map(({usesMetazone: m}) => [m._mzone, minutes(m._from), minutes(m._to)].join(",").replace(/,+$/, "")));
    else for (const [k, v] of Object.entries(node)) walk(path ? path + "/" + k : k, v);
  };
  walk("", info.metazoneInfo.timezone);
  add("CLDR_METAZONES", meta);
  const golden = {};
  for (const {mapZone: m} of info.metazones) golden[m._other + (m._territory === "001" ? "" : "," + m._territory)] = m._type;
  add("CLDR_GOLDEN", golden);
  const regions = {}, primary = Object.values(supplemental("primaryZones").primaryZones);
  const count = {};
  for (const [id, zone] of Object.entries(json("cldr-bcp47", "bcp47/timezone").keyword.u.tz)) {
    if (typeof zone !== "object" || !zone._alias || zone._deprecated) continue;
    const names = zone._alias.split(" "), region = zone._region ?? id.slice(0, 2).toUpperCase();
    for (const name of names.slice(1)) zoneAlias[name] = names[0];
    if (!names[0].includes("/") || /^(Etc|SystemV)\//.test(names[0])) continue;
    regions[names[0]] = region;
    count[region] = (count[region] ?? 0) + 1;
  }
  // A star marks zones named after their city because the country has several.
  for (const [zone, region] of Object.entries(regions)) if (count[region] > 1 && !primary.includes(zone)) regions[zone] += "*";
  add("CLDR_ZONE_ALIAS", zoneAlias);
  add("CLDR_ZONE_REGION", regions);
  add("CLDR_DAYLIGHT", daylight());
  return out;
}

// The zone tables lack ICU's daylight flag. A period between two lower offsets
// within a year counts as daylight time. List the spans in minutes where ICU
// differs. The flag can also change while the offset stays the same.
function daylight() {
  const source = readFileSync("engine/temporal_zones.blood", "utf8");
  const list = name => source.split(`const ${name}: `)[1].split("\n]\n")[0].split("= [")[1];
  const strings = name => [...list(name).matchAll(/"([^"]*)"/g)].map(m => m[1]);
  const names = strings("TZ_PRIMARY"), past = strings("TZ_PAST"), index = list("TZ_PAST_INDEX").match(/\d+/g).map(Number);
  const future = strings("TZ_FUTURE"), tail = list("TZ_FUTURE_INDEX").match(/\d+/g).map(Number);
  const number = (data, at, width) => {
    let n = 0;
    for (const c of data.slice(at, at + width)) n = n * 64 + (c === "/" ? 44 : c.charCodeAt(0) - 48);
    return n;
  };
  const out = {};
  names.forEach((zone, z) => {
    if (out[zone] !== undefined || !zone.includes("/") || zone.startsWith("Etc/")) return;
    const data = past[index[z]] + future[tail[z]].slice(3, 12), time = [-Infinity], offset = [number(data, 0, 3) - 86400];
    for (let at = 3; at < data.length; at += 9) {
      time.push(number(data, at, 6) - 2 ** 34);
      offset.push(number(data, at + 6, 3) - 86400);
    }
    const name = new Intl.DateTimeFormat("en", {timeZone: zone, timeZoneName: "long"});
    const shift = new Intl.DateTimeFormat("en", {timeZone: zone, timeZoneName: "longOffset"});
    const read = (format, t) => format.formatToParts(t * 1000).find(p => p.type === "timeZoneName").value;
    const flips = [], own = zone === "Europe/London" || zone === "Europe/Dublin", month = 30 * 86400;
    for (let i = 1; i < time.length && time[i] < 4102444800; i++) {
      const end = time[i + 1] ?? Math.max(time[i] + 2, 2e9);
      const guess = i + 1 < time.length && end - time[i] <= 366 * 86400 && offset[i - 1] < offset[i] && offset[i + 1] < offset[i];
      // Undefined without a name, except for zones that name daylight time themselves.
      const differs = t => {
        const [, sign, h, m, s] = /GMT(?:([+-])(\d\d):(\d\d)(?::(\d\d))?)?/.exec(read(shift, t));
        if ((sign ? (sign === "-" ? -1 : 1) * (h * 3600 + m * 60 + +(s ?? 0)) : 0) !== offset[i]) return;
        const label = read(name, t);
        if (!label.startsWith("GMT") || own) return /Daylight|Summer|Irish Standard/.test(label) !== guess;
      };
      let last = Math.max(time[i], -(2 ** 31)), state = differs(last), from = state ? last : undefined;
      while (last < end - 1) {
        const next = Math.min(last + month, end - 1), now = differs(next);
        if (now !== undefined && now !== !!state) {
          let low = last, high = next;
          while (high - low > 60) {
            const mid = Math.floor((low + high) / 120) * 60;
            if (differs(mid) === now) high = mid; else low = mid;
          }
          if (now) from = high; else { flips.push(from / 60 + "," + high / 60); from = undefined; }
        }
        if (now !== undefined) state = now;
        last = next;
      }
      if (from !== undefined) flips.push(from / 60 + "," + (time[i + 1] ? end / 60 : ""));
    }
    out[zone] = flips.join("\t");
  });
  return Object.fromEntries(Object.entries(out).filter(([, v]) => v));
}

export async function generate(offline) {
  if (process.versions.icu !== "78.3") throw Error("Expected ICU 78.3");
  try {
    await unpack(offline);
    parents = json("cldr-core", "supplemental/parentLocales").supplemental.parentLocales.parentLocale;
    locales = new Set(readdirSync(join(root, "cldr-dates-full", "package", "main")));
    order = [];
    const visit = tag => {
      if (!tag || order.includes(tag)) return;
      visit(parent(tag));
      order.push(tag);
    };
    writeFileSync("licenses/cldr.txt", readFileSync(join(root, "cldr-core", "package", "LICENSE")));
    visit("und");
    for (const tag of [...locales].sort()) if (LANGS.has(tag.split("-")[0])) visit(tag);
    for (const [kind, read] of Object.entries({dates, numbers, zones})) {
      const own = deltas(read);
      let output = HEADER + (kind === "numbers" ? shared() : ""), match = "";
      for (const tag of order) {
        const entries = kind === "dates" ? group(own[tag]) : own[tag];
        for (const [k, v] of Object.entries(entries)) if (/[|\n]/.test(k + v)) throw Error("Separator in " + tag + " " + k);
        if (!Object.keys(entries).length) continue;
        const name = `CLDR_${kind}_${tag.replaceAll("-", "_")}`.toUpperCase();
        output += `const ${name}: str = ${quote(table(entries))}\n`;
        match += `        "${tag}" => ${name},\n`;
      }
      output += `\nfn cldr_${kind}(locale: str) -> str {\n    match locale {\n${match}        _ => "",\n    }\n}\n`;
      writeFileSync(`engine/intl_cldr_${kind}.blood`, output);
      console.log(kind, Buffer.byteLength(output));
    }
  } finally {
    rmSync(root, {recursive: true});
  }
}

if (process.argv[1].endsWith("generate_locale_formats.mjs")) await generate(process.argv[2]);
