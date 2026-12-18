"""Render the original fictional studio product assets without external files."""
from pathlib import Path
import argparse

import numpy as np
from PIL import Image

W,H=1024,800
y,x=np.mgrid[0:H,0:W].astype("float32")
noise=np.random.default_rng(427).normal(0,1.15,(H,W)).astype("float32")


def background(tone):
    warm=16*np.exp(-((x-280)/580)**2-((y-110)/530)**2)-14*((x-W/2)/W)**2-11*y/H
    desk=np.where(y>570,3.5,0)
    cast=39*np.exp(-((x-575)/244)**2-((y-667)/26)**2)+12*np.exp(-((x-705)/220)**2-((y-674)/52)**2)
    lum=warm+desk-cast+noise
    return np.clip(np.array(tone,dtype="float32")[None,None,:]+lum[:,:,None],0,255)


def paint(image,mask,base,shade):
    layer=np.clip(np.array(base,dtype="float32")[None,None,:]+shade[:,:,None],0,255)
    image[mask]=layer[mask]


def lamp():
    image=background([222,215,194])
    cx=512
    rim=((x-cx)/168)**2+((y-638)/35)**2<=1
    metal=14*np.cos((x-cx)/123)+17*np.exp(-((x-cx+80)/36)**2)-20*(y-610)/82+noise
    paint(image,rim,[59,75,52],metal)
    profile=np.interp(y,[312,415,486,535,567,600,634],[41,54,99,128,123,96,96])
    ceramic=(y>=312)&(y<=634)&(np.abs(x-cx)<profile)
    width=np.clip((x-cx)/profile,-1,1)
    glaze=52*np.sqrt(np.maximum(0,1-width**2))-29*width+12*np.exp(-((width+.65)/.14)**2)-18*(y-380)/300
    glaze+=2.1*np.sin((y-320)*.22)*np.exp(-((y-582)/63)**2)+1.4*noise
    paint(image,ceramic,[58,79,56],glaze)
    pole=(abs(x-cx)<11)&(y>270)&(y<440)
    paint(image,pole,[129,113,78],19*np.cos((x-cx)/6)+noise)
    bottom=((x-cx)/250)**2+((y-410)/37)**2<1
    paint(image,bottom,[122,100,58],33*np.exp(-((x-cx+41)/198)**2)+noise)
    flare=np.interp(y,[190,390,418],[131,246,252])
    top=190-22*np.sqrt(np.maximum(0,1-((x-cx)/134)**2))
    hem=391+43*np.sqrt(np.maximum(0,1-((x-cx)/254)**2))
    shade=(y>=top)&(y<=hem)&(abs(x-cx)<=flare)
    u=(x-cx)/flare
    textile=18*np.sqrt(np.maximum(0,1-u**2))-22*u-22*(y-180)/260
    textile+=1.45*np.sin(x*4.01)+2*np.sin((x+.15*y)*.8)+noise
    paint(image,shade,[206,183,136],textile)
    seam=shade&(y>=hem-4.3)
    paint(image,seam,[159,130,80],13*np.cos(x/123)+noise)
    return image


def vase():
    image=background([229,208,188])
    cx=519
    foot=((x-cx)/159)**2+((y-635)/34)**2<=1
    paint(image,foot,[122,55,36],19*np.cos((x-cx)/88)+noise)
    profile=np.interp(y,[179,211,267,328,390,460,510,568,630,654],
                     [82,74,67,121,184,212,202,166,126,107])
    mask=(y>=179)&(y<654)&(abs(x-cx)<=profile)
    u=np.clip((x-cx)/profile,-1,1)
    side=48*np.sqrt(np.maximum(0,1-u**2))-36*u-19*(y-195)/470
    side+=9*np.sin(41*np.arcsin(u))+4*np.sin(82*np.arcsin(u))+1.8*noise
    paint(image,mask,[150,70,45],side)
    lip=((x-cx)/85)**2+((y-181)/21)**2<1
    paint(image,lip,[157,78,53],32*np.cos((x-cx)/103)+13*(180-y)/22+noise)
    cavity=((x-cx-2)/68)**2+((y-179)/13)**2<1
    paint(image,cavity,[53,25,21],21*(y-174)/18+noise)
    return image


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    args.output.mkdir(exist_ok=True)
    for name,scene in (("fjord-lamp",lamp()),("terra-vase",vase())):
        Image.fromarray(scene.astype("uint8"),"RGB").save(args.output/(name+".jpg"),quality=91,optimize=True)
