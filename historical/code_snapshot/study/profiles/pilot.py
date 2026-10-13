"""본실험 실행 코드와 RQ 모듈을 그대로 사용하는 축소 파일럿 입구.

준비만: python3 -m study.profiles.pilot
이 파일에는 문항 생성·선택 판정·통계 로직을 복제하지 않는다.
"""

from study.profiles.run import main


if __name__ == "__main__":
    main(default_phase="pilot", fixed_phase=True)
