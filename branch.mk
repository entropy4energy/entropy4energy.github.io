# dev-only pages and assets: the unpublished products (CHAOS, LOOP, Fusion
# Mirrors). main has no branch.mk, so the Makefile's -include skips this there
# and the two branches never edit the same line.
EXTRA_PREREQS=$(wildcard $(DATADIR)/tools.json)
EXTRA_HTMLFILES=tools chaos loop fusion-mirrors terms 404
EXTRA_CSSTARGETS=$(CSSBLD)/fusion-mirrors.css
EXTRA_JSTARGETS=$(JSBLD)/fusion-mirrors.js
EXTRA_JSCOPY=$(JSBLD)/fusion-mirrors.js
# its license files (README.txt there has the version and checksums), copied as it is. A pattern
# rule, so that it is never make's default goal (this file is read before the Makefile's "all").
