import sys

for i in range(20000):
    print(f"step {i} loss=0.123456789")
print("to stderr", file=sys.stderr)
