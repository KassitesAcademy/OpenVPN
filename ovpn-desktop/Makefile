.PHONY: test deb run clean
test:
	python3 -m unittest tests.test_core -v
	sudo python3 -m unittest tests.test_helper -v
deb:
	packaging/build-deb.sh
run:
	./ovpn-desktop
clean:
	rm -rf build
