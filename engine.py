"""Offline candidate scorer and 7-observation streaming equivalence reference."""
from pathlib import Path
import numpy as np
from forecast import Ranker,ZONES
from context2 import extended

NAMES={'prior':'原试用版','expanded':'仅扩大样本','dyn':'动态支援与交火','adv':'五秒窗口',
       'deep':'多层关系树','neural':'双时段网络','forest':'两组树平均','joint':'树与双时段网络',
       'long':'提前量融合'}
MIX={'prior':{'prior':1},'expanded':{'expanded':1},'dyn':{'dyn':1},'deep':{'deep':1},'adv':{'adv':1},
     'neural':{'n3':.72,'n5':.28},'forest':{'dyn':.5,'deep':.5},
     'joint':{'dyn':.35,'deep':.35,'n3':.22,'n5':.08},
     'long':{'dyn':.25,'deep':.25,'adv':.25,'n3':.15,'n5':.10}}
def neural(x,p):
    h=np.clip((x-p['mu'])/p['sd'],-5,5)
    for key in ['A','B']:
        h=np.maximum(h@p[key]+p[key.lower()],0.)
    logits=h@p['C']+p['c']-np.log(float(p['boost']))
    return 1/(1+np.exp(np.clip(-logits,-45,45)))

class FastTree:
    """Batch only; compared against safe numeric deployment code on each split."""
    def __init__(self,m):
        from sklearn.ensemble._hist_gradient_boosting.predictor import TreePredictor
        from sklearn.ensemble._hist_gradient_boosting.common import PREDICTOR_RECORD_DTYPE
        self.base=m.bias
        self.trees=[]
        empty=np.zeros((0,8),dtype=np.uint32)
        for values in m.trees:
            nodes=np.zeros(len(values),dtype=PREDICTOR_RECORD_DTYPE)
            for i,k in enumerate(['feature_idx','num_threshold','left','right','value']):nodes[k]=values[:,i]
            nodes['is_leaf']=(nodes['left']==nodes['right'])
            self.trees.append(TreePredictor(nodes,empty,empty))
    def predict(self,x):
        score=np.full(len(x),self.base)
        for tree in self.trees:score+=tree.predict(x,None,None,1)
        return 1/(1+np.exp(-score))

class Ensemble:
    def __init__(self,folder,keys,fast=False):
        self.keys=keys
        self.terms=set(k for key in keys for k in MIX[key])
        self.models={}
        self.fast=fast
        for term in sorted(self.terms-{'n3','n5'}):
            m=Ranker(Path(folder)/(term+'.npz'))
            self.models[term]=FastTree(m) if fast else m
        if {'n3','n5'}&self.terms:
            with np.load(Path(folder)/'net.npz',allow_pickle=False)as z:
                self.nn={k:z[k]for k in z.files}
    def score(self,x):
        flat=x.reshape(-1,x.shape[-1])
        if self.fast:flat=flat.astype('d',order='C')
        out={k:m.predict(flat)for k,m in self.models.items()}
        if {'n3','n5'}&self.terms:
            o=neural(flat.astype('f',copy=False),self.nn)
            out['n3'],out['n5']=o[:,0],o[:,1]
        return {k:sum(out[j]*weight for j,weight in MIX[k].items()).reshape(x.shape[:2])for k in self.keys}
    def step(self,seven,second):
        if seven.shape!=(7,12,13):raise ValueError('need seven complete consecutive seat snapshots')
        x=extended(seven,np.arange(second-6,second+1))
        return {k:v[0]for k,v in self.score(x).items()}
