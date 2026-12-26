package main

import (
	"fmt"
	"path/filepath"
	"sync"
	"testing"
)

func TestLocalViteHookCapturesAndParallelInvocations(t *testing.T) {
	config, root, err := readFixture(t, `
    import {counter} from './plugin'
    export default {plugins:[counter()],test:{globals:true}}
 `, map[string]string{"plugin.ts": `
    const prefix="module:"
    const make = (name:string) => prefix + name
    export function counter() {
      const match = make("counter")
      return { name:"sample", resolveId(id){if (id===match) return "\0"+id},
        load(id,options){if (id.endsWith(match)) return "export default "+JSON.stringify(options.ssr)},
        transform(code,id){if(id.endsWith(match)) return code.replace("true","17")}
      }
    }
 `})
	if err != nil {
		t.Fatal(err)
	}
	var jobs sync.WaitGroup
	for i := range 18 {
		jobs.Go(func() {
			id, err := config.resolveHook(filepath.Join(root, fmt.Sprintf("app%d.ts", i)), "module:counter")
			if err != nil || virtualID(id) != "\x00module:counter" {
				t.Errorf("resolveId %q %v", id, err)
				return
			}
			code, err := config.pluginSource(id, "", map[string]bool{}, false)
			if err != nil || code != "export default 17" {
				t.Errorf("result %q %v", code, err)
			}
		})
	}
	jobs.Wait()
}

func TestViteHookInputKeyIncludesHelperModules(t *testing.T) {
	c, dir, err := readFixture(t, `import {plugin} from './plugin';export default {plugins:[plugin]}`,
		map[string]string{"plugin.ts": `export const plugin={name:'a',transform(code){return code.replace("X","one")}}`})
	if err != nil {
		t.Fatal(err)
	}
	writeProjectFile(t, dir, "plugin.ts", `export const plugin={name:'a',transform(code){return code.replace("X","two")}}`)
	next, _, err := readVitest(filepath.Join(dir, "vitest.config.ts"), dir)
	if err != nil {
		t.Fatal(err)
	}
	if c.HookKey == "" || c.key() == next.key() {
		t.Fatal("captured source edit did not invalidate the graph")
	}
}
