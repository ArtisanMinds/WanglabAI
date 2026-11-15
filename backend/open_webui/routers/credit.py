from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from open_webui.models.credits import CreditLogSimpleModel, CreditLogs
from open_webui.models.users import UserModel, Users
from open_webui.utils.auth import get_verified_user, get_admin_user

router = APIRouter()

PAGE_ITEM_COUNT = 30


def _get_user_lookup_map(user_ids: list[str] | set[str]) -> dict[str, dict[str, str]]:
	if not user_ids:
		return {}

	users = Users.get_users(filter={"user_ids": list(user_ids)})
	return {
		user.id: {
			"name": user.name or "",
			"email": user.email or "",
			"aliases": user.aliases or "",
			"user_tags": user.user_tags or "",
		}
		for user in users.get("users", [])
	}


@router.get('/logs', response_model=list[CreditLogSimpleModel])
def list_credit_logs(
	page: int = Query(default=1, ge=1),
	limit: int = Query(default=30, ge=1, le=200),
	start_time: Optional[int] = Query(default=None, ge=0),
	end_time: Optional[int] = Query(default=None, ge=0),
	user: UserModel = Depends(get_verified_user),
) -> list[CreditLogSimpleModel]:
	if start_time is not None or end_time is not None:
		start = start_time or 0
		end = end_time if end_time is not None else 2**63 - 1
		if end < start:
			raise HTTPException(status_code=422, detail="Invalid time range")
		return CreditLogs.get_log_by_time_paged(
			start_time=start, end_time=end, user_ids=[user.id],
			offset=(page - 1) * limit, limit=limit,
		)
	return CreditLogs.get_credit_log_by_page(user_ids=[user.id], offset=(page - 1) * limit, limit=limit)


class DeleteLogsForm(BaseModel):
	timestamp: int = Field(gt=0)


class DeleteLogsResponse(BaseModel):
	affect_rows: int


@router.delete('/logs')
async def delete_credit_logs(
	form_data: DeleteLogsForm, _: UserModel = Depends(get_admin_user)
) -> DeleteLogsResponse:
	return DeleteLogsResponse(
		affect_rows=CreditLogs.delete_log_by_timestamp(form_data.timestamp)
	)


@router.get('/all_logs')
def get_all_logs(
	query: Optional[str] = None,
	user_id: Optional[str] = None,
	page: Optional[int] = None,
	limit: Optional[int] = None,
	start_time: Optional[int] = None,
	end_time: Optional[int] = None,
	_: UserModel = Depends(get_admin_user),
):
	page = page or 1
	limit = limit or PAGE_ITEM_COUNT
	offset = (page - 1) * limit

	user_ids = None
	text_query = None
	if query:
		users = Users.get_users(filter={'query': query})
		user_ids = [user.id for user in users.get('users', [])]
		text_query = query

	if start_time is not None or end_time is not None:
		effective_start = start_time or 0
		effective_end = end_time or int(2**31 - 1)
		results = CreditLogs.get_log_by_time_paged(
			start_time=effective_start,
			end_time=effective_end,
			user_ids=user_ids,
			text_query=text_query,
			exact_user_id=user_id,
			offset=offset,
			limit=limit,
		)
		total = CreditLogs.count_credit_log_by_time(
			start_time=effective_start,
			end_time=effective_end,
			user_ids=user_ids,
			text_query=text_query,
			exact_user_id=user_id,
		)
	else:
		results = CreditLogs.get_credit_log_by_page(
			user_ids=user_ids, text_query=text_query, exact_user_id=user_id, offset=offset, limit=limit
		)
		total = CreditLogs.count_credit_log(user_ids=user_ids, text_query=text_query, exact_user_id=user_id)

	user_map = _get_user_lookup_map(
		[result.user_id for result in results if getattr(result, 'user_id', None)]
	)
	serialized_results = []
	for result in results:
		user_info = user_map.get(result.user_id, {})
		serialized_results.append(
			{
				**result.model_dump(mode='json'),
				'username': user_info.get('name', ''),
				'email': user_info.get('email', ''),
				'aliases': user_info.get('aliases', ''),
				'user_tags': user_info.get('user_tags', '')
			}
		)

	return {'total': total, 'results': serialized_results}


class StatisticRequest(BaseModel):
	start_time: int
	end_time: int
	query: Optional[str] = None
	group_id: Optional[str] = None


@router.post('/statistics')
def get_statistics(
	form_data: StatisticRequest, _: UserModel = Depends(get_admin_user)
):
	user_filter = {}
	if form_data.query:
		user_filter['query'] = form_data.query
	if form_data.group_id:
		user_filter['group_ids'] = [form_data.group_id]

	user_ids = None
	if user_filter:
		users_result = Users.get_users(filter=user_filter)
		user_ids = [user.id for user in users_result.get('users', [])]

	if form_data.end_time <= form_data.start_time:
		raise HTTPException(status_code=422, detail="Invalid time range")

	aggregated = CreditLogs.get_statistics_by_time(
		form_data.start_time, form_data.end_time, user_ids
	)
	user_map = _get_user_lookup_map(
		[
			row['user_id']
			for row in aggregated.get('user_rows', [])
			if row.get('user_id')
		]
	)

	return {
		'usage': aggregated['usage'],
		'users': [
			{**row, **user_map.get(row['user_id'], {})}
			for row in aggregated.get('user_rows', [])
		],
		'total_tokens': aggregated.get('total_tokens', 0),
		'total_credit': aggregated.get('total_credit', 0),
		'model_cost_pie': aggregated.get('model_cost_pie', []),
		'model_token_pie': aggregated.get('model_token_pie', []),
		'user_cost_pie': [
			{
				'name': user_map.get(row['user_id'], {}).get('name') or row['user_id'],
				'value': row['total_credit']
			}
			for row in aggregated.get('user_rows', [])
		],
		'user_token_pie': [
			{
				'name': user_map.get(row['user_id'], {}).get('name') or row['user_id'],
				'value': row['total_tokens']
			}
			for row in aggregated.get('user_rows', [])
		]
	}
