PYTHON ?= /usr/bin/python3
PACKAGE := wemeet-window-share
# List release inputs explicitly. Never package local diagnostics or a working tree.
FILES := wemeet-niri.py README.md README.en.md LICENSE \
         tests/test_management.py tests/run_bus.py tests/portal_case.py \
         Makefile .gitattributes .gitignore .github/workflows/test.yml

.PHONY: test test-unit test-bus test-frontend dist
test: test-unit test-bus test-frontend

test-unit:
	$(PYTHON) -IB tests/test_management.py

test-bus:
	$(PYTHON) -IB tests/run_bus.py

test-frontend:
	$(PYTHON) -IB tests/run_bus.py --frontend

dist: $(FILES)
	@mkdir -p dist
	tar --format=ustar --mtime=@0 --owner=0 --group=0 --numeric-owner \
	    --mode='u+rw,go+r,go-w,a+X' --transform='s,^,$(PACKAGE)/,' \
	    -cf dist/$(PACKAGE).tar $(FILES)
	gzip -n -f dist/$(PACKAGE).tar
	cd dist && sha256sum $(PACKAGE).tar.gz > $(PACKAGE).tar.gz.sha256
