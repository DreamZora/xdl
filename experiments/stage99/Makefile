# Copy next to one app and supply protocol/ and cells/ explicitly.
XUMI ?= xumi
TOP ?= calibrator
LIB ?= 1
CELL ?= 1
LOCK ?= lock
VECTORS ?= short.jsonl

source_args = $(TOP).xum --library-root lib/$(LIB) --library-root protocol --extension cells/$(CELL)
compile = "$(XUMI)" $(source_args) --extension-lock "$(LOCK)/cells.lock"
ifeq ($(TOP),calibrator)
compile += --image LEVELS=levels.hex
endif

.PHONY: all record sources verify sim
all: verify
	@for fmt in v sv rtlil gates netmap; do \
	    $(compile) --emit $$fmt -o out/$$fmt || exit 1; done
	@for fmt in v sv binding; do \
	    $(compile) --device panel --emit $$fmt -o out/panel.$$fmt || exit 1; done
	$(compile) --verify-map out/netmap --verify-v out/v --verify-sv out/sv \
	    --verify-rtlil out/rtlil --verify-gates out/gates

# The source graph includes absolute extension paths. Keep the lock relocatable.
sources:
	@mkdir -p out
	"$(XUMI)" $(source_args) --emit source-graph -o out/graph
	jq --arg root "$$(pwd -P)/" 'walk(if type == "string" then ltrimstr($$root) else . end)' \
	    out/graph > out/sources.json

record: sources
	@test ! -e "$(LOCK)" || { echo 'Choose a fresh LOCK directory' >&2; exit 1; }
	"$(XUMI)" --extension cells/$(CELL) --emit extension-lock -o out/cells.lock
	mkdir "$(LOCK)"
	cp out/sources.json out/cells.lock "$(LOCK)/"
ifeq ($(TOP),calibrator)
	cp levels.hex "$(LOCK)/"
endif

verify: sources
	cmp "$(LOCK)/sources.json" out/sources.json
ifeq ($(TOP),calibrator)
	cmp "$(LOCK)/levels.hex" levels.hex
endif
	$(compile) --emit signature -o out/signature

sim: verify
	$(compile) --sim "$(VECTORS)"
