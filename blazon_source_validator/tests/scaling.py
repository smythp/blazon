"""Measured member-count/string-length probes, no invented speed threshold."""
import argparse
import importlib
import json
import sys
import time
from .support import call, prefix_allocation_probe


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--target',choices=['primary','shadow'],required=True)
    args=parser.parse_args()
    api=importlib.import_module('blazon_source_validator') if args.target=='primary' else importlib.import_module('.shadow',__package__)
    allocations=prefix_allocation_probe(api)
    rows=[]
    for count,length in [(32,8),(256,8),(2048,8),(8192,8),(32,4096),(256,4096),(2048,4096)]:
        members=[{'id':'x'*length+str(i),'relationships':{'collection':'c'}} for i in range(count)]
        previous=set();start=time.perf_counter()
        for i,member in enumerate(members):
            result=call(api,'replacement',member,member_index=i,collection_id='c',previous_member_ids=previous)
            assert result is None,'SCALING_VALID_MEMBER'
            previous.add(member['id'])
        elapsed=time.perf_counter()-start
        result=call(api,'replacement',members[-1],member_index=count,collection_id='c',previous_member_ids=previous)
        assert result is not None and result.code=='duplicate','SCALING_LAST_DUPLICATE'
        rows.append({'members':count,'id_padding':length,'seconds':elapsed,'seconds_per_member':elapsed/count})
    print(json.dumps({'target':args.target,'python':sys.version.split()[0],
                      'allocation_probes':allocations,'measurements':rows},indent=2))


if __name__=='__main__':main()
