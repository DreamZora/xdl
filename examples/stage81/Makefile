# Invoke make from this directory. Use a trusted xumi executable.
XUMI ?= xumi
MODE ?= even
ROOT ?= libs/$(MODE)
EXTRA_ROOT ?=
PACKAGE ?= status
LOCK ?= status.lock
VECTORS ?= vectors/$(MODE).jsonl

FLAGS = src/FrameCheck.xum --lib src/Fold.xum --library-root "$(ROOT)" \
        $(if $(strip $(EXTRA_ROOT)),--library-root "$(EXTRA_ROOT)") \
        --extension "$(PACKAGE)" --extension-lock "$(LOCK)"

# Always resolve the complete request, including previously absent indices.
# A consumer may use the files only after make succeeded and verified exists.
.PHONY: all lock
all:
	@mkdir -p build
	@rm -f build/verified
	"$(XUMI)" $(FLAGS) --sim "$(VECTORS)" > build/trace.jsonl
	"$(XUMI)" $(FLAGS) --emit source-graph -o build/sources.json
	"$(XUMI)" $(FLAGS) --emit v -o build/logical.v
	"$(XUMI)" $(FLAGS) --emit sv -o build/logical.sv
	"$(XUMI)" $(FLAGS) --device bench --emit v -o build/bound.v
	"$(XUMI)" $(FLAGS) --device bench --emit sv -o build/bound.sv
	"$(XUMI)" $(FLAGS) --device bench --emit binding -o build/binding.json
	@printf '%s\n' "$(MODE)" > build/verified

# Only after reviewing a package change. Run all separately.
lock:
	@rm -f build/verified
	"$(XUMI)" --extension "$(PACKAGE)" --emit extension-lock -o "$(LOCK)"
