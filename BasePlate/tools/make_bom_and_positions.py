import pcbnew,math,csv,collections,re
mm=1e6
b=pcbnew.LoadBoard('BasePlate.kicad_pcb')
# JLC library pads (number:(x,y) y down), from their part pages
J={'C2760089':{'1':(-1.91,2.9),'2':(-.64,2.9),'3':(.63,2.9),'4':(1.9,2.9)},
'C193381':{'1':(.9,.65),'2':(.9,0),'3':(.9,-.65),'4':(-.9,-.65),'5':(-.9,0),'6':(-.9,.65)},
'C53444':{'1':(1,.95),'2':(1,-.95),'3':(-1,0)},
'C82942':{'1':(-.95,1.15),'2':(0,1.15),'3':(.95,1.15),'4':(.95,-1.15),'5':(-.95,-1.15)},
'C2932744':{'1':(-1.61,0),'2':(1.61,0)},'C22355736':{'1':(-.42,0),'2':(.42,0)},
'C161692':{'1':(1.88,-1.68),'2':(.63,-1.68),'3':(-.62,-1.68),'4':(-1.87,-1.68)},
'C495732':{str(i+1):(5.63-1.25*i,-1.68) for i in range(10)},
'C2848870':{'1':(-3,0),'2':(0,0),'3':(3,0)},
'C21062':{'1':(1.4,-1.25),'2':(1.4,1.25),'3':(-1.4,1.25),'4':(-1.4,-1.25)},
'C108769':{'2':(-2.5,0),'1':(2.5,0)},          # their 1 is +, ours 1 is - : matched by polarity
'C428721':{'N':(-2.5,0),'P':(2.5,0)},          # their 1 is -
'C144394':{'3':(-2.5,0),'2':(0,0),'1':(2.5,0)},# matched by housing outline, not pin name
'C158012':{'2':(1.25,0),'1':(-1.25,0)},
'C151256':{'1':(-2.15,0),'2':(2.15,0)},        # pin 1 is the cathode on both
'C181255':{'1':(-1.97,-.98),'4':(-1.97,.98),'5':(-.98,1.97),'8':(.98,1.97),'9':(1.97,.98),'12':(1.97,-.98),'13':(.98,-1.97),'16':(-.98,-1.97)},
'C481766':{'1':(-1.18,-.75),'4':(-1.18,.75),'5':(-.5,.92),'8':(1.18,.75),'11':(1.18,-.75),'14':(-.5,-.92)}}
J['C161692c']=None;J.pop('C161692c')
# housing centre relative to pins centre in JLC's drawing (y down)
OFF={'C161692':(0,1.68),'C495732':(0,1.68)}
rows=[];bom=collections.OrderedDict();chk=[]
def key(f): r=f.GetReference();m=re.match(r'([A-Z]+)(\d+)',r);return (m.group(1),int(m.group(2))) if m else('zz',0)
for f in sorted(b.GetFootprints(),key=key):
    if f.IsExcludedFromBOM(): continue
    r=f.GetReference();c=f.GetField('LCSC').GetText();bot=f.GetLayer()==pcbnew.B_Cu
    sm=[p for p in f.Pads()]
    X0=min(p.GetBoundingBox().GetLeft() for p in sm);X1=max(p.GetBoundingBox().GetRight() for p in sm);Y0=min(p.GetBoundingBox().GetTop() for p in sm);Y1=max(p.GetBoundingBox().GetBottom() for p in sm)
    if f.GetOrientationDegrees()%90: # angled: use pad centres
        X0=X1=sum(p.GetPosition().x for p in sm)/len(sm);Y0=Y1=sum(p.GetPosition().y for p in sm)/len(sm)
    cx,cy=(X0+X1)/2/mm,(Y0+Y1)/2/mm
    plug=(180-f.GetOrientationDegrees() if bot else f.GetOrientationDegrees())%360
    rot=plug;err=None
    if c in J:
        L=J[c];P={}
        for p in sm:
            n=p.GetNumber()
            if n in L and n not in P: P[n]=(p.GetPosition().x/mm*(-1 if bot else 1),p.GetPosition().y/mm)
        assert set(P)==set(L),(r,P.keys())
        k=list(L);mp=[sum(P[n][i] for n in k)/len(k) for i in(0,1)];ml=[sum(L[n][i] for n in k)/len(k) for i in(0,1)]
        best=[]
        for d in range(0,360,15):
            a=math.radians(d);e=0
            for n in k:
                x,y=L[n][0]-ml[0],L[n][1]-ml[1];u=x*math.cos(a)+y*math.sin(a);v=-x*math.sin(a)+y*math.cos(a)
                e=max(e,math.hypot(u-(P[n][0]-mp[0]),v-(P[n][1]-mp[1])))
            best.append((e,d))
        best.sort();err,rot=best[0];chk.append((r,c,'plain',plug,'-> use',rot,'pad error',round(err,2),'next',round(best[1][0],2)))
    rows.append((r,'%.4fmm'%cx,'%.4fmm'%-cy,'Bottom' if bot else 'Top','%g'%rot))
    fp=f.GetFPIDAsString().split(':')[-1]
    if 'SMTSO' in f.GetValue(): fp=f.GetValue()
    bom.setdefault((f.GetValue(),fp,c),[]).append(r)
    if not re.fullmatch(r'C\d+',c): print('NO PART',r,c)
for x in chk: print(*x)
csv.writer(open('fab/BasePlateV1.3-positions.csv','w',newline='')).writerows([('Designator','Mid X','Mid Y','Layer','Rotation')]+rows)
csv.writer(open('fab/BasePlateV1.3-bom.csv','w',newline='')).writerows([('Comment','Designator','Footprint','LCSC Part #')]+[(v,','.join(r),fp,c) for (v,fp,c),r in bom.items()])
print(len(rows),'parts',len(bom),'lines')
for r in('J10','J16','J17','J18','Q1','Q2','F1'): print(r,[ (p.GetNumber(),p.GetLocalZoneConnection(),f.GetLocalZoneConnection()) for f in [b.FindFootprintByReference(r)] for p in f.Pads()][:4])
print({z.GetNetname():(z.GetPadConnection(),z.GetThermalReliefSpokeWidth()/mm) for z in b.Zones() if not z.GetIsRuleArea()})
