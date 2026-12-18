# 용돈 기입장 (budget_app)

터미널에서 쓰는 가계부. 수입과 지출을 기록하고, 월별로 요약하고, 예산을 넘겼는지 알려준다.

표준 라이브러리만 썼다. `pip install` 할 게 없다.

- Python 3.10 이상
- 저장 포맷: **JSONL** (한 줄에 레코드 하나)
- 주고받는 포맷: **CSV** (import/export)

## 실행 방법

```bash
git clone https://github.com/Yooch2/m2-1-allowance-book.git
cd m2-1-allowance-book
python -m budget_app --help
```

설치 과정은 없다. 받아서 바로 실행하면 된다.

모든 명령에 `--help` 를 붙이면 쓰는 법이 나온다.

```bash
python -m budget_app add --help
python -m budget_app export --help
```

### 공통 옵션

| 옵션 | 설명 |
| --- | --- |
| `--data-dir <경로>` | 저장 폴더를 바꾼다 (기본 `./data`) |
| `--verbose` | 실행 로그와 소요 시간을 stderr 로 출력한다 |

옵션 표기는 전부 `--` 로 통일했다.

## 빠른 시작 (5분)

처음부터 끝까지 한 번 돌려 보는 흐름이다. 그대로 따라 치면 된다.

```bash
# 1. 거래를 넣는다 (대화형)
$ python -m budget_app add
[안내] 저장 파일을 새로 만들었습니다: transactions.jsonl, categories.jsonl (기본 카테고리 생성), budgets.jsonl, recurring.jsonl
[안내] 등록된 카테고리: food, transport, rent, etc
날짜(YYYY-MM-DD): 2024-01-15
타입(income/expense): expense
카테고리: food
금액(양수): 15000
메모(선택): 점심
태그(쉼표로 구분, 없으면 엔터): meal
[저장 완료] id=TX-000001

# 2. 확인한다
$ python -m budget_app list --limit 5

# 3. 예산을 걸고 요약을 본다
$ python -m budget_app budget set --month 2024-01 --amount 10000
$ python -m budget_app summary --month 2024-01
총 지출: 15,000원
예산: 10,000원 (사용률 150.0%)
[경고] 예산을 5,000원 초과했습니다.

# 4. 내보내고 다시 가져온다
$ python -m budget_app export --out backup.csv --month 2024-01
$ python -m budget_app import --from backup.csv

# 5. 백업을 뜨고, 필요하면 되돌린다
$ python -m budget_app backup
$ python -m budget_app restore --list
$ python -m budget_app restore
```

### 껐다 켜도 남아 있다

파일에 쓰기 때문에 프로그램을 끝내도 데이터가 그대로다. 직접 확인하는 방법:

```bash
$ python -m budget_app add          # 거래 하나 넣고
[저장 완료] id=TX-000001

$ python -m budget_app list         # 끝났다가 다시 실행해도
TX-000001 | 2024-01-15 | expense | food |  15,000원 | 점심 #meal
(1건)

$ cat data/transactions.jsonl       # 파일에 실제로 들어 있다
{"id": "TX-000001", "date": "2024-01-15", ...}

$ python -m budget_app budget set --month 2024-01 --amount 500000
$ cat data/budgets.jsonl
{"month": "2024-01", "amount": 500000}
```

터미널을 닫았다 열어도, 컴퓨터를 껐다 켜도 같다. 저장 폴더(`./data`)만 그대로 있으면 된다.
다른 폴더에 따로 쓰고 싶으면 `--data-dir` 로 바꾼다 — 가계부를 두 개 쓰는 것과 같아진다.

```bash
$ python -m budget_app --data-dir ./용돈2024 list
```

## 왜 JSONL 인가

미션은 JSONL 과 CSV 중 하나를 고르라고 했다. 둘을 비교해 보고 **저장은 JSONL,
주고받기는 CSV** 로 갈랐다.

| | JSONL (저장용으로 채택) | CSV (주고받기용으로 채택) |
| --- | --- | --- |
| `tags` 같은 목록 | `["meal","lunch"]` 그대로 담긴다 | 쉼표를 따옴표로 감싸야 한다 |
| 메모 안의 쉼표 | 신경 쓸 일이 없다 | 매번 이스케이프 |
| 한 줄이 깨졌을 때 | **그 줄만 건너뛰면 된다** | 열이 밀려 그 뒤가 전부 어긋날 수 있다 |
| 필드 추가 | 줄마다 키가 있어 섞여 있어도 읽힌다 | 헤더를 바꾸면 기존 파일과 안 맞는다 |
| 사람이 읽기 | 키가 반복돼 장황하다 | 표라서 깔끔하다 |
| 엑셀로 열기 | 안 된다 | **바로 열린다** |
| 파일 크기 | 키가 반복돼 더 크다 | 작다 |

저장은 프로그램만 읽으니 **안전한 쪽(JSONL)**, 주고받기는 사람과 엑셀이 보니
**편한 쪽(CSV)**. 그래서 `import`/`export` 만 CSV 로 변환하고
(`CsvService`, `services.py 348`), 나머지는 전부 JSONL 이다.

JSON 배열 하나(`[{...}, {...}]`)로 저장하지 않은 이유도 같다. 거래 하나를 덧붙이려고
파일 전체를 다시 써야 하고, 가운데가 깨지면 전부 못 읽는다.

## 저장 파일

첫 실행 때 저장 폴더와 파일이 자동으로 만들어진다. 어디에 만들었는지 안내 문구로 알려준다.

```
data/
├── transactions.jsonl   거래 내역
├── categories.jsonl     카테고리 목록
├── budgets.jsonl        월 예산
├── recurring.jsonl      반복 내역 규칙
├── .lock                쓰기 중복을 막는 락 파일 (내용 없음)
└── backups/             backup 명령으로 만든 사본
    └── 20261215-213643/
        └── transactions-20261215-213643.jsonl
```

JSONL 은 한 줄이 JSON 하나다. 실제로 들어가는 모양:

```jsonl
{"id": "TX-000001", "date": "2024-01-15", "type": "expense", "category": "food", "amount": 15000, "memo": "점심", "tags": ["meal"]}
{"month": "2024-01", "amount": 500000}
{"name": "food"}
```

**카테고리 파일이 없을 때**는 기본 카테고리 `food`, `transport`, `rent`, `etc` 를 자동으로 만든다
(미션의 안 A). 처음 쓰는 사람이 `add` 부터 막히지 않게 하려고 이렇게 했다.

## 명령

| 명령 | 입력 방식 | 하는 일 |
| --- | --- | --- |
| `add` | 대화형 | 거래 추가 |
| `list` | 옵션 | 최신순 목록 |
| `search` | 옵션 | 조건 검색 |
| `summary` | 옵션 | 월별 요약 + 예산 사용률 |
| `update` | **옵션** | 거래 수정 |
| `delete` | 옵션 | 거래 삭제 |
| `budget set/list` | 옵션 | 월 예산 설정/조회 |
| `category add/list/remove` | 대화형 (list 는 즉시 출력) | 카테고리 관리 |
| `export` | 옵션 | 조건에 맞는 거래를 CSV 로 |
| `import` | 옵션 | CSV 를 거래로 |
| `backup` | — | 저장 파일 사본 만들기 |
| `restore` | 옵션 | 백업 시점으로 되돌리기 |
| `recurring add/list/remove/apply` | add·remove 는 대화형, apply 는 옵션 | 반복 내역 |

> **`update` 는 옵션 기반으로 고정했다.** 미션에서 둘 중 하나를 골라 문서에 못 박으라고 해서
> 옵션 방식을 택했다. 한 줄로 끝나고, 무엇을 무엇으로 바꿨는지 명령 자체에 남는다.

### add — 거래 추가 (대화형)

```
$ python -m budget_app add
[안내] 등록된 카테고리: food, transport, rent, etc
날짜(YYYY-MM-DD): 2024-01-15
타입(income/expense): expense
카테고리: food
금액(양수): 15000
메모(선택): 점심
태그(쉼표로 구분, 없으면 엔터): meal
[저장 완료] id=TX-000001
```

잘못 입력하면 그 항목만 다시 묻는다.

```
날짜(YYYY-MM-DD): 2024-13-40
[오류] 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).
[힌트] 예: 2024-01-15 / 달력에 없는 날짜입니다 (입력값: 2024-13-40)
날짜(YYYY-MM-DD):
```

### list / search — 조회

```
$ python -m budget_app list --limit 3
ID        | 날짜       | 타입    | 카테고리     |           금액 | 메모
----------+------------+---------+--------------+----------------+-----
TX-000006 | 2024-02-03 | expense | food         |        8,000원 | 국밥 #meal
TX-000005 | 2024-01-25 | expense | food         |       30,000원 | 치킨 #meal
TX-000004 | 2024-01-20 | expense | transport    |       20,000원 | 지하철 충전
(3건)
```

```bash
python -m budget_app search --from 2024-01-01 --to 2024-01-31
python -m budget_app search --category food --type expense
python -m budget_app search --q 점심            # 메모에 들어간 말로 찾기
python -m budget_app search --tag meal          # 태그로 찾기
python -m budget_app search --type expense --limit 5
```

`list` 와 `search` 는 파일을 통째로 읽지 않는다. 뒤에서부터 한 줄씩 읽어 내려오기 때문에
`--limit 3` 이면 파일 끝부분만 읽고 끝난다. 여기서 **최신순은 '최근에 등록한 순'**(파일에 쓴 역순)
이지 날짜순 정렬이 아니다. 날짜순으로 보고 싶으면 `search --from/--to` 로 기간을 좁히면 된다.

### summary — 월별 요약

```
$ python -m budget_app budget set --month 2024-01 --amount 500000
[저장 완료] 2024-01 예산 500,000원

$ python -m budget_app summary --month 2024-01 --top 3
[2024-01] 월별 요약
총 수입: 3,000,000원
총 지출: 215,000원
잔액: 2,785,000원
예산: 500,000원 (사용률 43.0%)
지출 TOP 3
1) rent              150,000원
2) food               45,000원
3) transport          20,000원
```

예산을 넘기면 경고가 붙는다.

```
예산: 100,000원 (사용률 215.0%)
[경고] 예산을 115,000원 초과했습니다.
```

거래가 없는 달은 이렇게 나온다.

```
$ python -m budget_app summary --month 2023-12
[2023-12] 월별 요약
[안내] 데이터 없음 - 이 달에 등록된 거래가 없습니다.
```

### update / delete — 수정과 삭제

```
$ python -m budget_app update --id TX-000005 --amount 32000 --memo "치킨 두마리"
[수정 완료] id=TX-000005
  변경 전: TX-000005 | 2024-01-25 | expense | food         |       30,000원 | 치킨 #meal
  변경 후: TX-000005 | 2024-01-25 | expense | food         |       32,000원 | 치킨 두마리 #meal

$ python -m budget_app delete --id TX-000001
[삭제 완료] id=TX-000001
  삭제한 내역: TX-000001 | 2024-01-15 | expense | food         |       15,000원 | 점심 #meal

$ python -m budget_app delete --id TX-999999
[오류] 없는 데이터입니다: id=TX-999999
[힌트] list 명령으로 존재하는 id 를 먼저 확인하세요.
```

JSONL 은 줄 길이가 제각각이라 가운데 한 줄만 고쳐 쓸 수 없다. 그래서 수정·삭제는 전체를
다시 쓴다. 다만 **임시 파일(`.tmp`)에 먼저 쓰고 `os.replace` 로 갈아 끼우기** 때문에,
쓰는 도중에 프로그램이 죽어도 파일이 반만 남는 일은 없다. 예전 파일 아니면 새 파일만 남는다.

### category — 카테고리 관리

```
$ python -m budget_app category add
카테고리명: salary
[저장 완료] category=salary

$ python -m budget_app category list
- food
- transport
- rent
- etc
- salary
(5개)
```

쓰고 있는 카테고리를 지우려 하면 그냥 지우지 않고 옮길 곳을 묻는다.

```
$ python -m budget_app category remove
삭제할 카테고리명: food
[안내] 'food' 을(를) 쓰는 거래가 2건 있습니다.
[안내] 옮길 카테고리를 입력하면 그쪽으로 바꾼 뒤 삭제합니다.
옮길 카테고리(엔터를 누르면 삭제 취소): transport
[삭제 완료] category=food
[안내] 거래 2건을 'transport' 로 옮겼습니다.
```

엔터만 치면 아무것도 지우지 않고 끝난다.

**삭제 정책** — 목록에 없는 카테고리를 가리키는 거래가 남지 않게 하는 게 목적이다.

| 상황 | 동작 | 거래는 |
| --- | --- | --- |
| 쓰는 거래가 **없다** | 바로 삭제 | 영향 없음 |
| 쓰는 거래가 **있고** 옮길 곳을 안 줬다 | **삭제를 막는다** (오류, 종료 코드 1) | 그대로 |
| 쓰는 거래가 **있고** 옮길 곳을 줬다 | 전부 옮긴 뒤 삭제 | `category` 가 새 값으로 바뀐다 |
| 옮길 곳이 등록 안 된 카테고리 | 거부 | 그대로 |
| 옮길 곳이 삭제할 카테고리와 같다 | 거부 | 그대로 |
| 대화형에서 엔터만 침 | 취소 (종료 코드 0) | 그대로 |

거래를 옮기는 건 `rename_category()` (`storage.py 364`)가 하고, 여기서도 임시 파일에
쓰고 교체한다. 옮기다 멈춰도 절반만 바뀐 파일은 안 생긴다.

판단 자체는 서비스 계층에 있다 — `CategoryService.remove()` (`services.py 293`).
카테고리 파일만 보면 알 수 없고 거래 파일까지 봐야 하는 규칙이라 저장소가 아니라
서비스에 뒀다.

### import / export — CSV 주고받기

```
$ python -m budget_app export --out export.csv --month 2024-01
[완료] export.csv (12 records)

$ python -m budget_app import --from samples/import_sample.csv
[완료] imported=4, skipped=0
```

`export` 는 기간 조건을 **하나 이상 반드시** 받는다. `--month YYYY-MM` 또는
`--from`/`--to` 중 하나는 있어야 한다. `--category`, `--type` 으로 더 좁힐 수도 있다.

`import` 는 한 줄이 잘못돼도 멈추지 않는다. 그 줄만 건너뛰고 이유를 알려준다.

```
$ python -m budget_app import --from samples/import_broken.csv
[완료] imported=1, skipped=4
  - 건너뜀 3번째 줄: 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).
  - 건너뜀 4번째 줄: 등록되지 않은 카테고리입니다: 없는카테고리
  - 건너뜀 5번째 줄: 금액은 0보다 커야 합니다 (입력값: -500).
  - 건너뜀 6번째 줄: 타입은 income 또는 expense 여야 합니다 (입력값: 수입).
```

**부분 성공 정책** — 왜 전부 되돌리지 않는가

| 무엇이 잘못됐나 | 어떻게 하나 | 이유 |
| --- | --- | --- |
| 파일이 없다 | 아무것도 안 하고 종료 코드 1 | 시작도 못 한다 |
| 필수 열이 빠졌다 | 아무것도 안 하고 종료 코드 1 | 파일 전체가 규격 밖이다 |
| **한 줄**의 날짜·금액·타입이 틀렸다 | 그 줄만 건너뛰고 계속 | 나머지 멀쩡한 줄까지 버릴 이유가 없다 |
| **한 줄**의 카테고리가 미등록 | 그 줄만 건너뛰고 계속 | 같음 |
| 전부 건너뛰었다 | `imported=0` 과 힌트 출력 (종료 코드 0) | 파일은 읽혔으니 실행 실패는 아니다 |

건너뛴 사유는 **줄 번호와 함께** 최대 10개까지 보여주고, 그보다 많으면
"그 밖에 N건 더 건너뜀"으로 요약한다 (`ImportReport`, `services.py 332`).
헤더가 1번째 줄이라 **사유에 찍히는 줄 번호는 2부터** 시작한다 — 파일을 열었을 때
그 줄로 바로 갈 수 있게 맞춘 것이다.

되돌리기(롤백)는 **안 만들었다.** 넣는다면 성공한 줄을 메모리에 모았다가 한 번에
`write_jsonl_atomic` 으로 쓰면 되는데, 그러면 파일 크기만큼 메모리를 쓰게 돼서
스트리밍으로 만든 의미가 없어진다. 대신 `backup` 을 먼저 뜨는 쪽을 권한다.

#### CSV 스키마

UTF-8, 헤더 포함. 컬럼 순서도 이대로다.

| column | 필수 | 설명 |
| --- | --- | --- |
| `date` | Y | `YYYY-MM-DD` |
| `type` | Y | `income` / `expense` |
| `category` | Y | 등록된 카테고리여야 한다. 아니면 그 줄은 건너뛴다 |
| `amount` | Y | 양수 정수 |
| `memo` | N | 문자열 |
| `tags` | N | 쉼표(`,`)로 구분한 문자열 |

```csv
date,type,category,amount,memo,tags
2024-03-02,income,salary,2500000,3월 월급,fixed
2024-03-03,expense,food,12000,김치찌개,"meal,lunch"
2024-03-07,expense,food,4500,"커피, 디저트",cafe
```

`tags` 안의 쉼표나 메모 안의 쉼표는 큰따옴표로 감싸면 된다. `csv` 모듈이 알아서 처리한다.

**인코딩과 헤더 규칙**

| | 읽을 때 (`import`) | 쓸 때 (`export`) |
| --- | --- | --- |
| 인코딩 | `utf-8-sig` — **엑셀이 붙이는 BOM 도 받아 준다** | `utf-8` (미션 규격) |
| 헤더 | 첫 줄 필수. 없으면 거부 | 항상 붙인다 |
| 열 순서 | 상관없다 (`DictReader` 가 이름으로 찾는다) | 위 표 순서 고정 |
| 없어도 되는 열 | `memo`, `tags` | 빈 값으로 쓴다 |
| 필수 열이 빠지면 | 어느 열이 없는지 알려주고 종료 코드 1 | — |
| 줄바꿈 | `newline=""` 로 열어 `csv` 모듈에 맡긴다 | 같음 |

읽을 때만 `utf-8-sig` 인 이유는, 엑셀에서 "CSV UTF-8"로 저장하면 파일 맨 앞에 BOM
(`\ufeff`)이 붙는데 그냥 `utf-8` 로 읽으면 첫 열 이름이 `\ufeffdate` 가 되어 헤더를
못 찾기 때문이다. `utf-8-sig` 는 BOM 이 있으면 떼고 없으면 그냥 읽는다.
export 한 파일을 그대로 import 해도 값이 그대로 돌아온다 (테스트로 확인).

샘플 파일은 `samples/` 에 있다.

- `samples/import_sample.csv` — 정상 4건
- `samples/import_broken.csv` — 일부러 틀린 줄을 섞어 둔 것

## 보너스 과제 4가지

미션 5절의 보너스는 선택이지만 **네 개 다 구현했다.** 각각 무엇을 요구했고, 어디에
구현했고, 어떻게 확인하는지 차례로 적는다.

| # | 미션이 요구한 것 | 구현 위치 | 확인 명령 |
| --- | --- | --- | --- |
| 1 | `backup` 실행 시 **타임스탬프가 포함된 백업 파일** 생성 | `storage.py` `backup_data_dir()` | `backup`, `restore` |
| 2 | 반복되는 내역을 **등록**하고 **특정 월에 자동 생성** | `storage.py` `RecurringStore`<br>`services.py` `RecurringService` | `recurring` |
| 3 | **외부 라이브러리 없이** 문자열 정렬로 가독성 개선 | `formatting.py` (별도 모듈) | 모든 조회 명령 |
| 4 | update/delete 시 **임시 파일에 쓰고 rename 으로 교체** | `storage.py` `write_jsonl_atomic()` | `update`, `delete` |

---

### 보너스 1 — 백업과 복원

> 배움 포인트: 파일 처리 + 운영 안전장치(복구 가능성)

**타임스탬프는 폴더 이름과 파일 이름 양쪽에 붙는다.**

```
$ python -m budget_app backup
[완료] 백업 4개 파일 -> data/backups/20261215-213643
  - budgets-20261215-213643.jsonl
  - categories-20261215-213643.jsonl
  - recurring-20261215-213643.jsonl
  - transactions-20261215-213643.jsonl
[안내] 되돌리려면 restore --at 20261215-213643
```

폴더에만 넣으면 파일을 다른 데로 옮겼을 때 언제 적 백업인지 알 수 없고, 파일에만 넣으면
한 시점의 파일 네 개가 흩어진다. 둘 다 넣으면 **폴더째 되돌리기도 쉽고, 파일 하나만
떼어 놔도 날짜가 따라다닌다.**

**실제로 되돌려 보기** — 실수로 지운 걸 살리는 흐름이다.

```bash
$ python -m budget_app backup
[완료] 백업 4개 파일 -> data/backups/20261215-213643

$ python -m budget_app delete --id TX-000001      # 실수로 지웠다 치고
[삭제 완료] id=TX-000001
$ python -m budget_app list
[안내] 조건에 맞는 거래가 없습니다.

$ python -m budget_app restore                    # 가장 최근 백업으로
[완료] 20261215-213643 시점으로 되돌렸습니다 (4개 파일)
  - budgets.jsonl
  - categories.jsonl
  - recurring.jsonl
  - transactions.jsonl
[안내] 되돌리기 직전 상태는 20261215-213644 으로 백업해 두었습니다.
[안내] 이 복원을 취소하려면 restore --at 20261215-213644

$ python -m budget_app list
TX-000001 | 2024-01-10 | expense | food | 15,000원 | 중요한 내역 #meal
```

복원한 파일은 **이름에서 타임스탬프를 떼고** 복사되므로 프로그램이 바로 읽는다.

**되돌리기 전에 지금 상태를 먼저 백업한다.** 엉뚱한 시점으로 되돌렸을 때 돌아올 자리가
없으면 안 되기 때문이다. 그래서 `restore` 를 한 번 더 쓰면 복원 자체를 취소할 수 있다.

```bash
$ python -m budget_app restore --list
저장된 백업 2개 (오래된 것부터)
  20261215-213643  파일 4개
  20261215-213644  파일 4개
[안내] 되돌리려면 restore --at 20261215-213644

$ python -m budget_app restore --at 20261215-213643   # 특정 시점으로
```

| 옵션 | 하는 일 |
| --- | --- |
| `restore` | 가장 최근 백업으로 되돌린다 |
| `restore --at YYYYMMDD-HHMMSS` | 그 시점으로 되돌린다 |
| `restore --list` | 저장된 백업 목록만 본다 |

**같은 초에 두 번 백업하면?** 이름이 겹친다. 그대로 덮어쓰면 **되돌릴 백업이 그 자리에서
사라진다** — 실제로 `restore` 가 직전 상태를 백업할 때 그 일이 났었다. 그래서 이미 있으면
`-2`, `-3` 을 붙인다 (`unique_stamp()`).

```bash
$ python -m budget_app backup; python -m budget_app backup
[완료] 백업 4개 파일 -> data/backups/20261215-213438
[완료] 백업 4개 파일 -> data/backups/20261215-213438-2
```

백업은 **락을 잡고 복사한다.** 쓰기 도중에 복사하면 파일마다 시점이 어긋난다.

---

### 보너스 2 — 반복 내역

> 배움 포인트: 규칙 기반 데이터 생성 + 예외 처리

월급·월세처럼 매달 같은 날 같은 금액이 오가는 내역은 규칙으로 등록해 두고 달마다 한 번에 넣는다.
규칙은 **네 번째 저장 파일**(`recurring.jsonl`)에 따로 쌓인다.

```
$ python -m budget_app recurring add
매달 며칠(1~28): 25
타입(income/expense): income
카테고리: salary
금액(양수): 2500000
메모(선택): 월급
태그(쉼표로 구분, 없으면 엔터): fixed
[저장 완료] id=RC-001 (매달 25일)
[안내] recurring apply --month YYYY-MM 로 그 달에 반영합니다.

$ python -m budget_app recurring apply --month 2024-04
[완료] created=1, skipped=0
  + TX-000002 | 2024-04-25 | income  | salary       |    2,500,000원 | 월급 #fixed #RC-001
```

**같은 달에 두 번 적용해도 중복되지 않는다.** 만들어진 거래에 규칙 id(`RC-001`)를 태그로
달아 두고, 적용 전에 그 달 거래의 태그를 한 번 훑어 이미 있는 규칙은 건너뛴다.

```
$ python -m budget_app recurring apply --month 2024-04
[완료] created=0, skipped=1
  - 건너뜀 RC-001: 이 달에 이미 적용돼 있습니다
```

**예외 처리** — 규칙 하나가 잘못돼도 나머지는 만든다. 예를 들어 규칙이 쓰던 카테고리를
지운 뒤 적용하면, 그 규칙만 건너뛰고 이유를 알려준다.

```
$ python -m budget_app recurring apply --month 2024-07
[완료] created=1, skipped=1
  + TX-000007 | 2024-07-05 | expense | rent | 500,000원 | 월세 #RC-002
  - 건너뜀 RC-001: 등록되지 않은 카테고리입니다: salary
```

| 명령 | 입력 방식 | 하는 일 |
| --- | --- | --- |
| `recurring add` | 대화형 | 규칙 등록 |
| `recurring list` | — | 등록된 규칙 보기 |
| `recurring remove` | 대화형 | 규칙 삭제 |
| `recurring apply --month YYYY-MM` | 옵션 | 그 달에 반영 |

일자를 **1~28 로 제한한 건 2월에도 있는 날짜만 쓰려고** 그랬다. 31일로 규칙을 만들면
2월에 적용할 수 없다. 검증은 거래와 같은 함수(`parse_day`, `parse_type`, `parse_amount`)를 쓴다.

---

### 보너스 3 — 테이블 정렬

> 배움 포인트: 콘솔 UX + 포맷터 분리

출력 포맷은 `formatting.py` 로 **따로 떼어 뒀다.** 저장소도 서비스도 화면 문구를 만들지 않는다.

```
$ python -m budget_app list --limit 3
ID        | 날짜       | 타입    | 카테고리     |           금액 | 메모
----------+------------+---------+--------------+----------------+-----
TX-000002 | 2024-04-25 | income  | salary       |    2,500,000원 | 월급 #fixed #RC-001
TX-000001 | 2024-01-10 | expense | food         |       15,000원 | 중요한 내역 #meal
(2건)
```

**한글은 터미널에서 두 칸을 쓴다.** `len()` 으로 세면 한글이 섞인 열이 어긋나기 때문에,
글자마다 동아시아 문자 폭을 확인해 실제 칸 수로 계산한다.

```python
# formatting.py
def display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)
```

`unicodedata` 는 표준 라이브러리다. **외부 라이브러리는 하나도 쓰지 않는다** — 패키지 전체가
쓰는 모듈을 세어 보면 21개 전부 표준이다.

```bash
$ python -c "
import ast, pathlib, sys
mods = set()
for f in pathlib.Path('budget_app').glob('*.py'):
    for n in ast.walk(ast.parse(f.read_text())):
        if isinstance(n, ast.Import): mods.update(a.name.split('.')[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module: mods.add(n.module.split('.')[0])
print(sorted(m for m in mods if m not in sys.stdlib_module_names) or '외부 의존 없음')"
외부 의존 없음
```

열 폭은 **고정값**이다. 데이터에 맞춰 늘리려면 모든 행을 먼저 모아 봐야 하는데,
그러면 `list`/`search` 의 제너레이터 스트리밍이 깨진다. 고정 폭이면 거래 한 건을 읽는
즉시 한 줄을 출력할 수 있다.

---

### 보너스 4 — 저장 원자성

> 배움 포인트: 파일 기반 트랜잭션/원자성 사고

미션은 `update`/`delete` 만 요구했지만, **쓰기 경로 전부**에 적용했다.

| 적용한 곳 | 무엇을 다시 쓰나 |
| --- | --- |
| `replace()` / `delete()` | 거래 수정·삭제 (미션 요구) |
| `rename_category()` | 카테고리를 옮기며 거래 전체 |
| `BudgetStore.set()` | 월 예산 (한 달에 하나뿐이라 덮어쓰기) |
| `CategoryStore.remove()` | 카테고리 목록 |
| `CsvService.export_csv()` | 내보내는 CSV |

```python
# storage.py write_jsonl_atomic()
tmp = path.with_name(path.name + ".tmp")
with tmp.open("w", encoding="utf-8") as fp:
    for record in records:
        fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    fp.flush()
    os.fsync(fp.fileno())      # 디스크까지 내려간 걸 확인하고
os.replace(tmp, path)          # 같은 파일시스템 안에서는 이 교체가 원자적
```

**직접 확인하기** — `os.replace` 를 잠시 가로채 어떤 경로를 거치는지 본다.

```bash
$ python -c "
import sys, pathlib, os; sys.path.insert(0, '.')
from budget_app import storage
d = pathlib.Path('data'); real = os.replace; seen = []
storage.os.replace = lambda s, t: (seen.append((pathlib.Path(s).name, pathlib.Path(t).name)), real(s, t))[1]
storage.TransactionRepository(d).delete('TX-000001')
print(seen[0][0], '->', seen[0][1])
print('임시 파일 잔여:', [p.name for p in d.glob('*.tmp')] or '없음')"
transactions.jsonl.tmp -> transactions.jsonl
임시 파일 잔여: 없음
```

쓰는 도중 예외가 나면 임시 파일을 지우고 **원본은 손대지 않는다.** 테스트에서 일부러
예외를 던져 확인한다 (`test_쓰기가_중간에_실패하면_원본이_그대로_남는다`).

그런데 `os.replace` 가 원자적이라는 건 **"반쯤 쓰인 파일이 안 남는다"**는 뜻이지
**"그 사이에 끼어든 변경을 지켜 준다"**는 뜻이 아니다. 그래서 파일 락까지 붙였다 —
다음 절에서 이어진다.

---

## 동시에 실행했을 때

터미널 두 개에서 같이 돌리거나, 스크립트로 여러 개를 띄우면 무슨 일이 생기는가.
**처음엔 안 막아 뒀다가, 실제로 데이터가 날아가는 걸 확인하고 막았다.**

### 무엇이 문제였나

`os.replace` 가 원자적이라는 건 **"반쯤 쓰인 파일이 남지 않는다"**는 뜻이지,
**"그 사이에 끼어든 변경을 지켜 준다"**는 뜻이 아니다. 수정·삭제는 이렇게 돈다.

```
① 파일을 끝까지 읽으면서  ② 임시 파일에 쓰고  ③ os.replace 로 교체
                                              ↑
                              ②가 끝나고 ③ 직전의 이 틈에
                              다른 쪽이 한 줄을 덧붙이면,
                              그 줄은 임시 파일에 없으므로 교체되며 사라진다
```

실제로 재현했다. 거래 100건에서 `delete` 를 돌리면서 그 틈에 `add` 를 끼워 넣으니
**추가한 줄이 사라지고 99줄이 남았다.** 틈은 수 밀리초지만 없는 게 아니다.

id 도 겹쳤다. `next_id()` 로 번호를 읽고 그 번호로 쓰기까지 사이에 다른 쪽이
같은 번호를 읽으면 같은 id 가 두 번 나온다. **동시에 40건을 넣으니 8건이 겹쳤다.**

### 어떻게 막았나

쓰기 작업 전체를 **저장 폴더 락(`data/.lock`)으로 줄 세운다.**
Unix 계열에서는 `fcntl.flock`, Windows 에서는 `msvcrt.locking` 을 쓴다.

```python
# storage.py — 쓰기 메서드에 붙인다
@with_data_lock
@timed
@log_call
def delete(self, tx_id: str) -> None: ...
```

| 작업 | 락 | 왜 |
| --- | :---: | --- |
| `add`, `add_many` | O | 번호 읽기와 쓰기를 한 묶음으로 |
| `replace`, `delete`, `rename_category` | O | 전체 재작성 중 끼어들기 차단 |
| `category add/remove`, `budget set`, `recurring add/remove` | O | 같은 이유 |
| `list`, `search`, `summary`, `export` 등 **읽기 전부** | **X** | 아래 참고 |

**읽기는 일부러 락을 잡지 않는다.** 교체가 원자적이라 읽는 쪽은 '옛 파일' 아니면
'새 파일' 중 하나를 온전히 보게 된다. 읽기에도 락을 걸면 `summary` 를 돌리는 동안
`add` 가 멈춰 서는데, 얻는 게 없다. 다만 **추가(append) 중인 마지막 줄을 반쯤 읽을 수는
있다.** 그 줄은 JSON 으로 파싱되지 않아 경고 로그를 남기고 건너뛴다 — JSONL 이라
그 한 줄만 버리면 된다.

`id` 는 바깥에서 받지 않고 **락을 잡은 뒤 저장소가 직접 매긴다.**
'번호 읽기'와 '그 번호로 쓰기'가 떨어져 있으면 그 사이가 뚫리기 때문이다.

### 충돌이 났을 때의 기준

| 상황 | 어떻게 되나 |
| --- | --- |
| 두 쪽이 동시에 쓰려 함 | **먼저 잡은 쪽이 끝날 때까지 기다린다** (거부가 아니라 대기) |
| 기다리는 시간 | 쓰기 한 번이 밀리초 단위라 체감되지 않는다 (동시 20건에 5ms) |
| 같은 거래를 둘이 수정 | **나중에 쓴 쪽이 이긴다** (last-write-wins). 버전 비교는 하지 않는다 |
| 없는 id 를 수정·삭제 | 락을 잡은 뒤 다시 확인하므로, 그 사이 지워졌으면 `[오류] 없는 데이터입니다` |
| 락을 잡은 프로세스가 죽음 | **OS 가 알아서 푼다.** `flock` 은 프로세스가 끝나면 해제된다 |
| 재시도 | 하지 않는다. 기다렸다 들어가므로 재시도할 일이 없다 |

마지막 줄이 중요하다. 락 파일을 직접 만들고 지우는 방식(`O_CREAT|O_EXCL`)이었다면
프로세스가 중간에 죽을 때 **락 파일이 남아 아무도 못 쓰게 된다.** `flock` 은 파일이
아니라 열린 파일에 거는 잠금이라 그런 일이 없다. `data/.lock` 이 남아 있어도 상관없다.

### 한계

- **Windows 는 `msvcrt.locking` 으로 갈라 쓴다.** `fcntl` 과 달리 `LK_LOCK` 이
  10초 만에 포기하기 때문에, 풀릴 때까지 다시 걸되 `LOCK_WAIT_SECONDS`(120초) 상한을 뒀다.
  상한을 넘기면 조용히 넘어가지 않고 `AppError` 로 알린다.
  **실기 검증은 못 했다** — 손에 있는 환경이 macOS 뿐이라, 호출 경로만
  가짜 `msvcrt` 로 테스트에 고정해 뒀다(`WindowsLockTest`)
- **둘 다 없는 환경에서는** 예전처럼 락 없이 돌아가고 경고를 남긴다
- **네트워크 드라이브(NFS 등)에서는 `flock` 이 제대로 안 걸릴 수 있다.** 저장 폴더는
  로컬 디스크를 쓰는 걸 전제로 한다
- **같은 거래를 둘이 고치면 나중 쪽이 이긴다.** 누가 먼저 고쳤는지 알려 주려면
  거래마다 버전 번호를 두고 `update` 때 비교해야 한다 (옵티미스틱 락). 1인용 가계부라
  거기까진 하지 않았다

### 직접 확인하기

```bash
# 터미널 두 개에서 동시에 넣어도 id 가 안 겹친다
$ for i in 1 2 3 4 5 6 7 8; do
    (printf "2024-03-0$i\nexpense\nfood\n$((i*100))\n동시$i\n\n" \
      | python -m budget_app add > /dev/null) &
  done; wait
$ python -m budget_app list --limit 8    # TX-000001 ~ TX-000008, 중복 없음
```

테스트로도 고정해 뒀다 (`ConcurrencyTest`). **락을 꺼 보면 세 개 다 실패한다** —
그래야 테스트가 락을 검증하고 있다고 말할 수 있다.

| 테스트 | 무엇을 보나 |
| --- | --- |
| `test_동시에_추가해도_id가_겹치지_않는다` | 24건을 동시에 넣고 고유 id 24개인지 |
| `test_락을_잡은_쪽이_끝날_때까지_기다린다` | 들어간 순서가 `A 잡음 → B 시도 → A 놓음 → B 들어옴` 인지 |
| `test_재작성_도중에_추가한_줄이_사라지지_않는다` | `os.replace` 직전 틈을 벌려 최악의 타이밍을 만들고, 그래도 안 사라지는지 |

## 오류 처리와 종료 코드

스택트레이스는 띄우지 않는다. 원인과 해결 힌트만 보여준다.

```
[오류] 금액은 0보다 커야 합니다 (입력값: -500).
[힌트] 지출도 양수로 적고, 수입/지출은 type 으로 구분합니다.
```

**오류 유형별로 다른 안내가 나간다** (`decorators.py 37`)

| 안에서 터진 것 | 화면 | 힌트 |
| --- | --- | --- |
| `ValidationError` (입력이 규칙에 안 맞음) | `[오류] 금액은 0보다 커야 합니다 (입력값: -500).` | 올바른 입력 예 |
| `NotFoundError` (없는 id·규칙·파일) | `[오류] 없는 데이터입니다: id=TX-999999` | `list` 로 확인하라고 안내 |
| `OSError` (권한·경로 문제) | `[오류] 파일을 다룰 수 없습니다: Permission denied` | 저장 폴더 경로와 권한 확인 |
| `KeyboardInterrupt` (Ctrl+C) | `[중단] 사용자가 입력을 취소했습니다.` | — |
| 그 밖의 예외 | `[오류] 예상하지 못한 문제가 발생했습니다: KeyError` | `--verbose` 로 다시 실행 |

마지막 줄이 중요하다. 예상 못 한 예외도 **스택트레이스 대신 예외 이름만** 보여주고,
원래 예외는 `log.debug(..., exc_info=True)` 로 남겨 둔다. 그래서 `--verbose` 를 켜면
개발자는 전체 내용을 볼 수 있다. 숨긴 게 아니라 기본값을 끈 것이다.

대화형 입력(`add`, `category`, `recurring add`)에서는 `ValidationError` 만
**그 항목을 다시 묻는 것으로** 처리한다. 프로그램을 끝내지 않는다 (`cli.py 123` `ask()`).

| 상황 | 종료 코드 |
| --- | --- |
| 정상 | `0` |
| 오류 (잘못된 입력, 없는 데이터, 파일 문제) | `1` |
| 명령어·옵션 자체가 틀림 (argparse) | `2` |

```bash
python -m budget_app delete --id TX-999999; echo $?   # 1
```

무슨 일이 있었는지 자세히 보려면 `--verbose` 를 붙인다. 데코레이터가 남긴 함수 호출 로그와
소요 시간이 stderr 로 나온다.

## 코드 구조

한 파일에 몰아넣지 않고 책임별로 나눴다.

```
budget_app/
├── __main__.py     python -m budget_app 진입점 (종료 코드 반환)
├── cli.py          명령 해석(argparse)과 대화형 입력
├── services.py     업무 규칙 - 검증·검색·요약·CSV·반복 내역
├── storage.py      파일 입출력 - JSONL 읽기/쓰기, 원자적 교체, 백업
├── models.py       데이터 구조(dataclass)와 입력 검증 함수
├── formatting.py   콘솔 출력 포맷 (한글 폭 계산해서 열 맞추기)
├── decorators.py   공통 관심사 - 예외/로그/시간 측정
└── errors.py       사용자에게 보여줄 오류 타입과 종료 코드
```

호출 방향은 한쪽이다. `cli → services → storage → models`. 아래쪽은 위쪽을 모른다.
그래서 `storage` 는 화면을 전혀 건드리지 않고, `models` 는 파일이 어디 있는지도 모른다.

**`add` 명령 하나가 지나가는 길**

```
사용자 입력
   │
   ├─ cli.cmd_add()              날짜·금액을 input() 으로 받는다
   │     ↓                       틀리면 그 항목만 다시 묻는다
   │  models.parse_date()        "2024-13-40" → ValidationError
   │     ↓
   ├─ services.TransactionService.create()
   │     ↓                       카테고리가 등록돼 있나? (업무 규칙)
   │  storage.CategoryStore.list()
   │     ↓
   ├─ storage.TransactionRepository.next_id()
   │     ↓                       마지막 줄 하나만 읽어 번호를 센다
   │  storage.append_jsonl()     파일 끝에 한 줄 덧붙인다
   │     ↓
   └─ cli: "[저장 완료] id=TX-000001"
```

**`delete` 는 한 군데가 더 있다**

```
cli.cmd_delete()
   ↓  repo.get(id)              없으면 NotFoundError → [오류] + 종료 코드 1
services.delete()
   ↓
storage.delete()                 ① _exists() 로 먼저 확인 (헛수고 방지)
   ↓                             ② 그 줄만 빼고 임시 파일에 다시 쓰기
storage.write_jsonl_atomic()     ③ os.replace 로 교체
```

**계층을 나눈 게 말뿐이 아니라는 증거**

```bash
$ grep -c "print(" budget_app/storage.py      # 0 — 저장소는 화면을 모른다
$ grep -c "open(" budget_app/models.py        # 0 — 모델은 파일을 모른다
$ grep -c "input(" budget_app/services.py     # 0 — 서비스는 사용자를 모른다
```

`TransactionService` 와 `CategoryService` 를 나눈 기준도 같다.
거래를 넣고 빼는 규칙은 `TransactionService` 에, "쓰고 있는 카테고리는 함부로 못 지운다"는
규칙은 `CategoryService` 에 있다. 후자는 **카테고리 파일과 거래 파일을 둘 다 봐야**
판단할 수 있어서, 저장소 어느 한쪽에도 넣을 수 없었다.

주요 클래스

| 클래스 | 하는 일 |
| --- | --- |
| `Transaction`, `Budget`, `RecurringRule` | 데이터 구조 (`dataclass`) |
| `TransactionRepository` | 거래 파일 읽기/쓰기 |
| `CategoryStore`, `BudgetStore`, `RecurringStore` | 각 파일 담당 |
| `TransactionService` | 거래 추가·수정·삭제·검색 규칙 |
| `BudgetService` | 월별 집계와 예산 판정 |
| `CategoryService` | 카테고리 삭제 정책 |
| `CsvService` | CSV 변환 |
| `RecurringService` | 반복 규칙 적용 |

### 제너레이터를 쓴 곳

`iter_jsonl` / `iter_jsonl_reverse` 가 `yield` 로 한 줄씩 넘긴다. 받는 쪽이 한 건을
다 쓸 때까지 다음 줄은 읽지도 않기 때문에, 파일이 몇만 줄이어도 메모리에는 한 줄만 올라온다.

`search` 는 그 위에 제너레이터 식으로 필터만 얹었다.

```python
stream = (tx for tx in self.repo.iter_latest() if conditions.matches(tx))
return itertools.islice(stream, limit) if limit else stream
```

결과를 리스트로 모으지 않아서, 조건에 맞는 게 금방 `limit` 만큼 나오면 파일 앞부분은
아예 읽지 않는다.

**얼마나 차이 나는지 재 봤다.** 거래 10만 건(14.0 MB)으로 측정한 결과다.

```
$ python tools/bench_streaming.py

[1] list --limit 3 — 최신 3건만 필요한 경우
  제너레이터 역순 읽기 (이 프로그램)        최대 메모리       151 KB        0.5 ms
  전체 readlines + sort (안 쓴 방식)       최대 메모리    98,248 KB      429.5 ms
  => 메모리 649배, 시간 793배 차이

[2] summary --month — 한 달치 합계
  순방향 스트리밍 집계 (이 프로그램)        최대 메모리       172 KB      481.8 ms
  전체를 리스트로 올린 뒤 집계             최대 메모리    52,772 KB      612.3 ms
  => 메모리 306배 차이
```

중요한 건 배수가 아니라 **제너레이터 쪽 메모리가 건수와 상관없이 151 KB 로 일정하다**는 점이다.
5만 건으로 줄여서 재도 똑같이 151 KB 가 나온다. 전체 로드 쪽은 건수에 비례해서 늘어난다.

측정 스크립트는 `tools/bench_streaming.py` 에 있다. 건수를 바꿔서 직접 돌려볼 수 있다.

```bash
python tools/bench_streaming.py 500000
```

**여기서 더 키우려면** (지금은 안 한 것)

| 한계 | 지금 | 더 커지면 |
| --- | --- | --- |
| `summary` 가 매번 전 기간을 훑는다 | 10만 건에 0.5초 | 월별 합계를 따로 캐시 파일에 적어 두기 |
| `search` 에 색인이 없다 | 조건에 안 맞아도 줄마다 확인 | 날짜·카테고리별 오프셋 색인 파일 |
| `update`/`delete` 가 전체 재작성 | 10만 건에 0.5초 | 삭제 표시만 남기고 나중에 한꺼번에 정리(compaction) |
| 거래가 한 파일에 전부 | 14 MB | 연·월 단위로 파일 쪼개기 (`2024-01.jsonl`) |

전부 SQLite 로 옮기면 한 번에 해결되지만, 미션이 파일 기반 저장을 연습하는 과제라
파일로 어디까지 되는지를 보여주는 쪽을 택했다.

### 데코레이터를 쓴 곳

3개를 만들어 **23곳**에 붙였다.

| 데코레이터 | 목적 | 왜 거기 붙였나 | 붙인 곳 |
| --- | --- | --- | --- |
| `@handle_errors` | 예외 → `[오류]`/`[힌트]` + 종료 코드 | **명령이 지나가는 길목이 한 곳**이라 여기만 막으면 모든 명령이 보호된다 | `cli.run()` 1곳 |
| `@log_call` | 어떤 인자로 불렸는지 로그 | **데이터를 바꾸는 함수**만. 조회는 로그를 남겨도 쓸모가 없다 | 21곳 (아래) |
| `@timed` | 소요 시간 측정 | **파일을 통째로 다시 쓰거나 전부 훑는 함수**만. 가벼운 함수까지 재면 로그만 지저분해진다 | 10곳 (아래) |

`@log_call` 과 `@timed` 가 붙은 자리 — 직접 확인하려면
`grep -rn "@log_call\|@timed" budget_app/`

| 파일 | 함수 | `@timed` | `@log_call` | 왜 |
| --- | --- | :---: | :---: | --- |
| storage | `write_jsonl_atomic()` | O | | 전체 재작성의 실제 비용이 여기 모인다 |
| storage | `replace()` / `delete()` | O | O | 수정·삭제는 파일을 다시 쓴다 |
| storage | `rename_category()` | O | O | 거래 전부를 훑어 카테고리를 바꾼다 |
| storage | `add_many()` | O | O | import 로 수천 건이 들어올 수 있다 |
| storage | `backup_data_dir()` | O | O | 파일 복사라 커질수록 느려진다 |
| storage | `add()`, `set()`, `remove()` | | O | 한 줄 쓰기라 시간은 안 재도 된다 |
| services | `summarize()` | O | O | 그 달을 찾으려 전 기간을 훑는다 |
| services | `import_csv()` / `export_csv()` | O | O | 건수에 비례해 오래 걸린다 |
| services | `apply()` (반복 내역) | O | O | 규칙 수만큼 거래를 만든다 |
| services | `create()`, `update()`, `delete()` 등 | | O | 데이터를 바꾸는 입구 |

예외 처리와 로그는 거의 모든 명령에 필요하지만 '용돈 기입장'이라는 본래 일과는 상관이 없다.
각 함수에 `try/except` 를 흩뿌리는 대신 한곳에 모아 두면, 출력 문구를 바꿀 때도 한 군데만 고친다.

**쌓은 순서에도 뜻이 있다.** `@timed` 를 `@log_call` 위에 붙였으니 바깥이 `timed` 다.
그래서 측정 시간 안에 로그를 찍는 시간까지 들어간다. 반대로 했으면 순수 실행 시간만 쟀을 것이다.
둘 다 debug 로그라 여기선 차이가 없지만, 순서가 결과를 바꾼다는 건 알고 붙였다.

```python
# storage.py 386
@timed          # ← 바깥
@log_call       # ← 안쪽
def replace(self, tx_id: str, updated: Transaction) -> None:
```

**직접 보려면** `--verbose` 를 붙인다.

```bash
$ python -m budget_app --verbose delete --id TX-000001
[DEBUG] budget_app: call delete(args=('TX-000001',), kwargs={})    # services 계층 진입
[DEBUG] budget_app: call delete(args=('TX-000001',), kwargs={})    # storage 계층 진입
[DEBUG] budget_app: write_jsonl_atomic 소요 0.2ms                  # 실제 파일 교체
[DEBUG] budget_app: done delete                                    # storage 빠져나옴
[DEBUG] budget_app: delete 소요 0.3ms                              # storage @timed
[DEBUG] budget_app: done delete                                    # services 빠져나옴
[삭제 완료] id=TX-000001
  삭제한 내역: TX-000001 | 2024-01-15 | expense | food | 15,000원 | 점심
```

`call delete` 가 **두 번** 찍히는 건 버그가 아니다. `services.delete()` 와
`storage.delete()` 양쪽에 `@log_call` 이 붙어 있어서, 로그만 봐도 **계층을 몇 개
통과했는지** 보인다. 들어간 순서와 빠져나온 순서가 거울처럼 뒤집혀 있는 것도 그래서다.

### 타입 힌트를 쓴 곳

타입 힌트는 주석이 아니라 **계약**이다. 함수 본문을 안 읽어도 뭘 넣고 뭐가 나오는지 알 수 있다.

**전후 비교 — 같은 함수, 힌트만 뺀 것**

```python
# 힌트가 없으면: 이 함수를 쓰려면 본문을 읽어야 한다
def latest(self, limit=None):
    ...
# limit 에 "10" 같은 문자열을 넣어도 되나? 반환값을 두 번 돌려도 되나? 모른다.

# 힌트가 있으면: 시그니처만 보고 끝 (services.py 149)
def latest(self, limit: int | None = None) -> Iterator[Transaction]:
    ...
# limit 는 정수 아니면 None, 반환값은 리스트가 아니라 한 번만 도는 흐름.
```

**실제로 버그를 막은 자리**

`BudgetStore.get()` 의 반환형에 `None` 을 적어 뒀더니, 쓰는 쪽에서 바로 `.amount` 를
쓰려는 순간 에디터가 경고를 띄웠다. 그래서 분기를 넣었다.

```python
# storage.py 469 — "없을 수도 있다"를 타입으로 못 박았다
def get(self, month: str) -> Budget | None:
    for budget in self.list():
        if budget.month == month:
            return budget
    return None

# services.py 269 — 그래서 이 분기를 넣게 됐다
budget=budget.amount if budget else None,
#      ^^^^^^^^^^^^^ 예산을 한 번도 설정 안 한 달이면 budget 이 None 이라
#                    바로 .amount 를 쓰면 AttributeError 가 난다
```

`-> Budget` 이라고만 적었으면 "항상 있다"는 뜻이 되어서, 예산 없는 달에 `summary` 를
돌리는 순간 터졌을 것이다. 실제로 그런 달이 있고, 테스트에도 있다
(`test_거래가_없는_달은_데이터_없음`).

**반환형으로 "두 번 돌릴 수 있는지"를 구분한다**

| 반환형 | 읽는 사람이 알게 되는 것 | 예 |
| --- | --- | --- |
| `Iterator[Transaction]` | 리스트가 아니다. **한 번만** 돌릴 수 있다 | `iter_latest()`, `iter_all()` |
| `list[Budget]` | 다 모아서 준다. 여러 번 돌려도 된다 | `BudgetStore.list()` |
| `Budget \| None` | **없을 수 있다.** 바로 속성에 접근하면 안 된다 | `BudgetStore.get()` |
| `int` (명령 처리기 전부) | 돌려주는 값이 **종료 코드**다 | `cmd_add()`, `cmd_list()` … |

이 구분이 실제로 코드를 바꿨다. 카테고리 목록은 `add` 할 때 "중복인지" 보고 "등록된 목록"도
보여줘야 해서 두 번 쓴다. 그래서 일부러 제너레이터가 아니라 `list[str]` 로 받는다.

```python
# storage.py 215 — 두 번 봐야 하니까 리스트로
def list(self) -> list[str]:
    return [str(row["name"]) for row in iter_jsonl(self.path) if "name" in row]
```

**데이터 구조도 같은 방식으로 계약을 적어 뒀다**

```python
# models.py 25
@dataclass
class Transaction:
    id: str
    date: str          # YYYY-MM-DD
    type: str          # income | expense
    category: str
    amount: int        # 양수
    memo: str = ""
    tags: list[str] = field(default_factory=list)
```

`amount: int` 라고 적혀 있으니 `"15000"` 문자열이 들어오면 안 된다는 걸 알 수 있고,
`tags: list[str]` 이라 쉼표로 이어 붙인 문자열이 아니라 목록이라는 게 드러난다.
실제로 CSV 에서 읽을 때 `parse_tags()` 로 목록으로 바꿔 넣는 이유가 이것이다.

**솔직한 한계** — 파이썬은 타입 힌트를 **실행할 때 검사하지 않는다.**
값이 규칙에 맞는지는 `models.py` 의 `parse_*` 함수가 따로 본다.
타입 힌트가 하는 일은 읽는 사람과 에디터에게 계약을 알려주는 것뿐이다.
`mypy` 같은 검사기를 돌리면 더 잡히겠지만, 외부 라이브러리 금지 제약이라 설치하지 않았다.

## 테스트

```bash
python -m unittest discover -s tests -v
```

표준 `unittest` 만 쓴다. 53개가 돈다.

입력 검증, 역순 스트리밍(블록 경계 포함), 쓰기 실패 시 원본 보존, CRUD, 검색 조건,
월별 집계와 예산 초과, 카테고리 삭제 정책, CSV 왕복, 반복 내역 중복 방지,
한글 열 맞춤, 그리고 CLI 종료 코드까지 본다.

백업·복원 테스트 6개(`BackupRestoreTest`)는 파일명 타임스탬프, 같은 초 충돌,
복원과 복원 취소까지 본다.

동시 쓰기 테스트 3개(`ConcurrencyTest`)는 **락을 꺼 보면 전부 실패한다.**
직접 확인하려면 `storage.py` 의 `import fcntl` 을 `fcntl = None` 로 바꾸고 돌려 보면 된다.

Windows 락 테스트 4개(`WindowsLockTest`)는 `fcntl` 을 `None` 으로 두고 가짜 `msvcrt` 를
끼워, 락을 잡고 푸는 순서·재시도·상한 초과·수단이 없을 때를 본다. 이쪽도
`_acquire()` 의 `msvcrt.locking` 호출을 빼면 **3개가 실패한다.**

```bash
python -m unittest tests.test_budget_app.ConcurrencyTest -v
```
