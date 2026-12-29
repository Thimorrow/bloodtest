"""Weak built-ins under the standalone interpreter and Node."""

from pathlib import Path
import subprocess
import tempfile
import unittest

BLOODJS = Path(__file__).resolve().parents[1] / "bloodjs"


class WeakReferences(unittest.TestCase):
    def compare(self, source, expected):
        with tempfile.TemporaryDirectory() as root:
            for binary in ("node", BLOODJS):
                with self.subTest(binary=binary):
                    result = subprocess.run([binary, "-e", source], cwd=root,
                                            capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, 0, result)
                    self.assertEqual(result.stdout.splitlines(), expected)

    def test_intrinsics_and_brand(self):
        self.compare("""
            function rejects(f) {
                try { f(); } catch (e) { return e instanceof TypeError; }
                return false;
            }
            for (const [C, arg, method] of [[WeakRef, {}, "deref"],
                    [FinalizationRegistry, () => {}, "register"],
                    [FinalizationRegistry, () => {}, "unregister"]]) {
                const obj = new C(arg), proto = C.prototype, fn = proto[method];
                const d = Object.getOwnPropertyDescriptor(proto, method);
                console.log(C.name, C.length, fn.name, fn.length, d.writable, d.enumerable, d.configurable);
                console.log(Object.isExtensible(obj), Reflect.ownKeys(obj).length, obj[method] === fn,
                            Object.prototype.toString.call(obj));
                const fake = Object.create(proto);
                console.log(fake instanceof C, rejects(() => C(arg)), rejects(() => new fn({})),
                            rejects(() => fn.call(fake, {})), rejects(() => fn.call(new Proxy(obj, {}), {})));
            }
            console.log(rejects(() => new FinalizationRegistry(WeakRef.prototype)),
                        new FinalizationRegistry(class Cleanup {}) instanceof FinalizationRegistry);
        """, ["WeakRef 1 deref 0 true false true", "true 0 true [object WeakRef]",
              "true true true true true", "FinalizationRegistry 1 register 2 true false true",
              "true 0 true [object FinalizationRegistry]", "true true true true true",
              "FinalizationRegistry 1 unregister 1 true false true",
              "true 0 true [object FinalizationRegistry]", "true true true true true", "true true"])

    def test_symbols_and_duplicate_tokens(self):
        self.compare("""
            const token = Symbol("id"), other = Symbol("id"), global = Symbol.for("id");
            const registry = new FinalizationRegistry(() => {});
            for (const key of [token, Symbol.iterator, Object(global)]) {
                const map = new WeakMap([[key, 12]]), set = new WeakSet([key]);
                console.log(new WeakRef(key).deref() === key, map.get(key), set.has(key));
                registry.register(key, "held", token);
            }
            registry.register(other, 1, other);
            console.log(registry.unregister(token), registry.unregister(token), registry.unregister(other));
            for (const bad of [() => new WeakRef(global), () => registry.register(global, 1),
                    () => registry.register(token, token), () => registry.register(token, 2, global),
                    () => registry.unregister(global), () => new WeakSet([global]),
                    () => new WeakMap([[global, 1]])]) {
                try { bad(); } catch (e) { console.log(e.name); }
            }
        """, ["true 12 true"] * 3 + ["true false true"] + ["TypeError"] * 7)

    def test_derived_and_distinct_new_target(self):
        self.compare("""
            const key = Symbol();
            class Ref extends WeakRef {
                constructor(target) { super(target); this.ctor = new.target; }
                read() { return super.deref(); }
            }
            class Registry extends FinalizationRegistry {}
            const ref = new Ref(key), registry = new Registry(() => {});
            console.log(ref instanceof Ref, ref instanceof WeakRef, ref.ctor === Ref, ref.read() === key);
            registry.register(key, null, key);
            console.log(registry instanceof Registry, registry instanceof FinalizationRegistry, registry.unregister(key));
            class M extends WeakMap { set(k, v) { return super.set(k, v + 1); } }
            class S extends WeakSet {}
            const map = new M([[key, 4]]), set = new S([key]);
            console.log(map.get(key), map.set(key, 1) === map, map instanceof WeakMap, set.has(key), set.add(key) === set);
            function Other() {}
            const alt = Reflect.construct(WeakRef, [key], Other);
            console.log(alt instanceof Other, alt instanceof WeakRef, typeof alt.deref,
                        WeakRef.prototype.deref.call(alt) === key);
            Other.prototype = null;
            console.log(Reflect.construct(WeakRef, [key], Other).deref() === key);
        """, ["true true true true", "true true true", "5 true true true true",
              "true false undefined true", "true"])

    def test_symbol_wrappers_and_species(self):
        self.compare("""
            "use strict";
            const key = Symbol("id"), box = Object(key), obj = { [key]: 1, fallback: 2 };
            console.log(obj[box]);
            try { key.extra = 1; } catch (e) { console.log(e.name); }
            delete Symbol.prototype[Symbol.toPrimitive];
            Object.defineProperty(Symbol.prototype, "valueOf", { get() { return () => 37; } });
            Symbol.prototype.toString = () => "fallback";
            console.log(box == 37, +box, obj[box]);
            try { key < 1; } catch (e) { console.log(e.name); }
            class Pattern extends RegExp {}
            console.log(Pattern[Symbol.species] === Pattern);
        """, ["1", "TypeError", "true 37 2", "TypeError", "true"])

    def test_new_target_get_and_registry_brand(self):
        self.compare("""
            const key = {}, proto = {};
            let gets = 0;
            const ctor = new Proxy(function() {}, {
                get(target, name) { if (name === "prototype") { gets++; return proto; } }
            });
            for (const C of [WeakRef, FinalizationRegistry]) {
                try { Reflect.construct(C, [0], ctor); } catch (e) { console.log(e.name, gets); }
            }
            const registry = Reflect.construct(FinalizationRegistry, [() => {}], ctor);
            const {register, unregister} = FinalizationRegistry.prototype;
            register.call(registry, key, 1, key);
            console.log(gets, Object.getPrototypeOf(registry) === proto, typeof registry.register,
                        unregister.call(registry, key));
            const map = Reflect.construct(WeakMap, [], ctor);
            console.log(gets, WeakMap.prototype.set.call(map, key, 3) === map, WeakMap.prototype.get.call(map, key));
        """, ["TypeError 0", "TypeError 0", "1 true undefined true", "2 true 3"])

    def test_shared_methods_and_live_targets(self):
        self.compare("""
            const target = {}, token = {};
            const ref = Object.freeze(new WeakRef(target));
            const registry = Object.freeze(new FinalizationRegistry(() => {}));
            const original = WeakRef.prototype.deref;
            WeakRef.prototype.deref = () => 1;
            console.log(ref.deref(), original.call(ref) === target);
            delete WeakRef.prototype.deref;
            console.log(typeof ref.deref);
            registry.register(target, "held", token);
            class Links extends WeakMap {}
            const links = new Links([[target, token]]);
            for (let i = 0; i < 12000; i++) {
                const ephemeral = {i};
                links.set(ephemeral, {ephemeral});
                if (links.get(ephemeral).ephemeral !== ephemeral) throw new Error("lost key");
            }
            console.log(original.call(ref) === target, links.get(target) === token, registry.unregister(token));
        """, ["1 true", "undefined", "true true true"])
