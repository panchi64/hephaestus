from greeter.cli import main


def test_greets_by_name():
    assert main(["Ada"]) == "Hello, Ada!"
