"""Report retained source text, noise and accepted/rejected fixture counts."""
import json
import time
from extraction import analyze, normalized
from fixtures import IDENTITY,CASES,REQUIRED,FORBIDDEN

def main():
    report=[]
    for label,raw,url,valid in CASES:
        started=time.perf_counter()
        result=analyze(raw,url,IDENTITY)
        body=normalized(result.get('candidate_text',''))
        row={'case':label,'correct_identity':valid,'status':result['status'],
             'reason':result.get('reason'),'preserved_required':sum(normalized(p) in body for p in REQUIRED),
             'noise_matches':sum(normalized(p) in body for p in FORBIDDEN),
             'milliseconds':round((time.perf_counter()-started)*1000,2)}
        if not valid and row['status']!='REJECTED':
            raise AssertionError('Invalid source accepted')
        if row['noise_matches']:
            raise AssertionError('Unrelated or hidden content retained')
        report.append(row)
    summary={'synthetic_only':True,'cases':len(report),
             'valid_identity_cases':sum(row['correct_identity'] for row in report),
             'candidate_cases':sum(row['status']=='CANDIDATE' for row in report),
             'wrong_identity_rejected':sum(not row['correct_identity'] and row['status']=='REJECTED' for row in report),
             'cases_detail':report}
    print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
