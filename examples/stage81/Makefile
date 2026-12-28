# Invoke make from this directory. Use a trusted xdl executable.
XDL ?= xdl
MODE ?= even
ROOT ?= libs/$(MODE)
EXTRA_ROOT ?=
PACKAGE ?= status
LOCK ?= status.lock
VECTORS ?= vectors/$(MODE).jsonl

FLAGS = src/FrameCheck.xdl --lib src/Fold.xdl --library-root "$(ROOT)" \
        $(if $(strip $(EXTRA_ROOT)),--library-root "$(EXTRA_ROOT)") \
        --extension "$(PACKAGE)" --extension-lock "$(LOCK)"

# Always resolve the complete request, including previously absent indices.
# A consumer may use the files only after make succeeded and verified exists.
.PHONY: all lock
all:
	@mkdir -p build
	@rm -f build/verified
	"$(XDL)" $(FLAGS) --sim "$(VECTORS)" > build/trace.jsonl
	"$(XDL)" $(FLAGS) --emit source-graph -o build/sources.json
	"$(XDL)" $(FLAGS) --emit v -o build/logical.v
	"$(XDL)" $(FLAGS) --emit sv -o build/logical.sv
	"$(XDL)" $(FLAGS) --device bench --emit v -o build/bound.v
	"$(XDL)" $(FLAGS) --device bench --emit sv -o build/bound.sv
	"$(XDL)" $(FLAGS) --device bench --emit binding -o build/binding.json
	@printf '%s\n' "$(MODE)" > build/verified

# Only after reviewing a package change. Run all separately.
lock:
	@rm -f build/verified
	"$(XDL)" --extension "$(PACKAGE)" --emit extension-lock -o "$(LOCK)"
