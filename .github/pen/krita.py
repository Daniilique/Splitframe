"""Temporary: draws in Krita on the main screen with the mouse, then with the pen. krita.py <driver> <krita.app> <folder>"""
import os
import subprocess
import sys
import time

from PIL import Image, ImageChops

driver, app, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
paper = os.path.abspath(os.path.join(out, "paper.png"))
Image.new("RGB", (1600, 1200), "white").save(paper)


def shot(name):
    path = os.path.join(out, name + ".png")
    subprocess.run(["screencapture", "-x", path], check=True)
    return Image.open(path).convert("L")


log = open(os.path.join(out, "krita.log"), "w")
krita = subprocess.Popen([os.path.join(app, "Contents/MacOS/krita"), "--nosplash", paper], stdout=log, stderr=log)
for i in range(16):
    time.sleep(5)
    im = shot("0-start")
    W, H = im.size
    middle = [im.getpixel((int(W * x / 20), int(H * y / 20))) for x in range(8, 13) for y in range(8, 13)]
    if min(middle) > 245:
        break
print("white in the middle after", (i + 1) * 5, "s:", min(middle) > 245, "exit", krita.poll(), (W, H), flush=True)
subprocess.run(["osascript", "-e", 'tell application "krita" to activate'], timeout=20, check=False)
time.sleep(5)
pen = subprocess.Popen([driver], stdin=subprocess.PIPE, text=True)


def send(line, wait=.012):
    pen.stdin.write(line + "\n")
    pen.stdin.flush()
    time.sleep(wait)


def thickness(a, b, y):
    diff = ImageChops.difference(a, b)
    return [sum(diff.getpixel((int(W * fx), yy)) > 60 for yy in range(int(H * y) - 40, int(H * y) + 40)) for fx in (.42, .48, .54, .58)]


def n(f):
    return round(f * 65535)


send(f"move {n(.5)} {n(.5)}", 1)
before = shot("1-before")
send(f"move {n(.4)} {n(.42)}", .3)
send("button 0 1")
for i in range(41):
    send(f"move {n(.4 + .2 * i / 40)} {n(.42)}")
send("button 0 0", 2)
mouse = shot("2-mouse")
print("mouse line thickness", thickness(before, mouse, .42), flush=True)
send(f"pen {n(.4)} {n(.58)} 0 0 0 8", .3)
for i in range(41):
    send(f"pen {n(.4 + .2 * i / 40)} {n(.58)} {n(.05 + .95 * i / 40)} 10 -10 9")
send(f"pen {n(.6)} {n(.58)} 0 0 0 8")
send(f"pen {n(.6)} {n(.58)} 0 0 0 0", 2)
after = shot("3-pen")
print("pen line thickness", thickness(mouse, after, .58), "(pressure 5% to 100%)", flush=True)
pen.stdin.close()
pen.wait()
krita.kill()
print(open(log.name).read()[-2500:])
