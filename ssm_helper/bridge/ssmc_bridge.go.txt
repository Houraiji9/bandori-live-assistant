// SPDX-License-Identifier: GPL-3.0-or-later
// Added local SSMC-v1 input bridge. This file is NOT an upstream parser.
// No upstream generation, graph colouring or gesture code is modified here.
package scores

import (
    "encoding/binary"
    "fmt"
    "math"
    "os"
)

func ReadLocalSSMC(path string) (Chart,error) {
    data,err:=os.ReadFile(path);if err!=nil { return nil,err }
    if len(data)<16 || string(data[:4])!="SSMC" || binary.LittleEndian.Uint16(data[4:6])!=1 { return nil,fmt.Errorf("expected readable local SSMC v1") }
    count:=int(binary.LittleEndian.Uint32(data[6:10]))
    if count<1 || count>100000 || len(data)!=16+48*count { return nil,fmt.Errorf("invalid SSMC row count/size") }
    stars:=make([]*star,count);kinds:=make([]int32,count);links:=make([][3]int32,count)
    for i:=0;i<count;i++ {
        row:=data[16+48*i:16+48*(i+1)]
        number:=func(at int) float64 { return math.Float64frombits(binary.LittleEndian.Uint64(row[at:at+8])) }
        sec,x,width,angle:=number(0),number(8),number(16),number(24)
        kind:=int32(binary.LittleEndian.Uint32(row[32:36]));kinds[i]=kind
        for j:=0;j<3;j++ { links[i][j]=int32(binary.LittleEndian.Uint32(row[36+4*j:40+4*j])) }
        // Angle may be NaN as a legitimate unused non-flick sentinel. Only
        // consumed flick directions are validated below; width is always used.
        if math.IsNaN(sec)||math.IsInf(sec,0)||sec<0||sec>86400||math.IsNaN(x)||math.IsInf(x,0)||math.IsNaN(width)||math.IsInf(width,0)||x < -1.0/12-1e-8 || x>13.0/12+1e-8 || math.Abs(width-1.0/6)>1e-7 { return nil,fmt.Errorf("invalid SSMC geometry/time row %d",i) }
        switch kind { case 0,1,3,4,7,12,13: default:return nil,fmt.Errorf("unsupported SSMC kind %d",kind) }
        s:=newStar(sec,x,width);stars[i]=s
        // SSMC 7 is a single isolated visible slide point, with no link or
        // held interval. Use upstream tap semantics (configured TapDuration),
        // not a degenerate slide whose release would be only ms+1.
        if kind==1 || kind==7 || kind==13 { s.markAsTap() }
        if kind==3 { s.markAsTap().markAsHead() }
        if kind==12 || kind==13 {
            if !(math.Abs(angle)<1e-7 || math.Abs(angle-math.Pi/2)<1e-7 || math.Abs(angle-math.Pi)<1e-7) { return nil,fmt.Errorf("unsupported flick direction row %d",i) }
            s.direction=angle
        }
    }
    chart:=Chart{}
    for i,s:=range stars {
        kind:=kinds[i];prev,next,root:=links[i][0],links[i][1],links[i][2]
        switch kind {
        case 1,7,13:
            if prev!=-1 || next!=-1 || root!=-1 { return nil,fmt.Errorf("invalid isolated links row %d",i) }
            chart=append(chart,s)
        case 3:
            if prev!=-1 || root!=-1 || next<0 || int(next)>=count || links[next][0]!=int32(i) { return nil,fmt.Errorf("invalid head links row %d",i) }
            s.next=stars[next]
        default:
            if prev<0||int(prev)>=count||root<0||int(root)>=count||kinds[root]!=3||links[prev][1]!=int32(i)||stars[prev].seconds>s.seconds { return nil,fmt.Errorf("invalid chain links row %d",i) }
            s.prev=stars[prev];s.head=stars[root]
            if kind==0 {
                if next<0||int(next)>=count||links[next][0]!=int32(i) { return nil,fmt.Errorf("invalid continuation row %d",i) }
                s.next=stars[next]
            } else {
                if next!=-1 { return nil,fmt.Errorf("invalid tail row %d",i) }
                s.markAsEnd();chart=append(chart,s)
            }
        }
    }
    // A finite walk verifies every exported chain, preventing malformed cycles
    // before passing pointers to the unmodified upstream iterator.
    for _,s:=range chart {
        if !s.isSlide() { continue }
        cur:=s.head
        for steps:=0;;steps++ {
            if steps>count || cur==nil { return nil,fmt.Errorf("cyclic/incomplete SSMC chain") }
            if cur==s && cur.isEnd() { break }
            cur=cur.next
        }
    }
    return chart,nil
}
